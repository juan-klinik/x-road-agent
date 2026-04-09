"""Persistent on-disk queue for metric/certificate payloads.

Backed by a single SQLite file. Operations are synchronous because the
overhead is sub-millisecond and the database lives on the local filesystem;
wrapping them in ``asyncio.to_thread`` would add complexity for no benefit.
If profiling ever shows otherwise, the wrapper is trivial to add.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Iterable

import structlog

from agent.utils import iso_utc, now_utc

logger = structlog.get_logger(__name__)


SCHEMA = """
CREATE TABLE IF NOT EXISTS pending_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS ix_pending_metrics_endpoint
    ON pending_metrics(endpoint, id);

CREATE INDEX IF NOT EXISTS ix_pending_metrics_created_at
    ON pending_metrics(created_at);
"""


class MetricBuffer:
    """File-backed FIFO queue for outbound payloads.

    The buffer stores raw JSON strings (already serialized by the caller) so
    that the schema is independent of any pydantic/dataclass changes.
    """

    def __init__(self, db_path: str, max_age_hours: int = 24) -> None:
        self.db_path = db_path
        self.max_age_hours = max_age_hours
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        # WAL gives us crash-tolerance + concurrent reads.
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.executescript(SCHEMA)

    # ------------------------------------------------------------------
    # Mutation
    # ------------------------------------------------------------------
    def add(self, endpoint: str, payload_json: str) -> int:
        """Append a payload. Returns the new row id."""
        cur = self._conn.execute(
            "INSERT INTO pending_metrics (payload, endpoint, created_at) "
            "VALUES (?, ?, ?)",
            (payload_json, endpoint, iso_utc(now_utc())),
        )
        return int(cur.lastrowid or 0)

    def delete(self, ids: Iterable[int]) -> int:
        ids_list = list(ids)
        if not ids_list:
            return 0
        placeholders = ",".join("?" for _ in ids_list)
        cur = self._conn.execute(
            f"DELETE FROM pending_metrics WHERE id IN ({placeholders})",
            ids_list,
        )
        return cur.rowcount or 0

    def mark_failed(self, ids: Iterable[int]) -> None:
        ids_list = list(ids)
        if not ids_list:
            return
        placeholders = ",".join("?" for _ in ids_list)
        self._conn.execute(
            f"UPDATE pending_metrics SET retry_count = retry_count + 1 "
            f"WHERE id IN ({placeholders})",
            ids_list,
        )

    def prune_old(self) -> int:
        """Drop rows older than ``max_age_hours``. Returns count removed."""
        cutoff = iso_utc(now_utc() - timedelta(hours=self.max_age_hours))
        cur = self._conn.execute(
            "DELETE FROM pending_metrics WHERE created_at < ?", (cutoff,)
        )
        removed = cur.rowcount or 0
        if removed:
            logger.warning("buffer_pruned", removed=removed, cutoff=cutoff)
        return removed

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------
    def pop_batch(
        self, limit: int = 100, endpoint: str | None = None
    ) -> list[tuple[int, str, str]]:
        """Return up to ``limit`` rows as ``(id, endpoint, payload)`` tuples.

        Rows are *not* removed — call :meth:`delete` after a successful send.
        """
        if endpoint is None:
            cur = self._conn.execute(
                "SELECT id, endpoint, payload FROM pending_metrics "
                "ORDER BY id ASC LIMIT ?",
                (limit,),
            )
        else:
            cur = self._conn.execute(
                "SELECT id, endpoint, payload FROM pending_metrics "
                "WHERE endpoint = ? ORDER BY id ASC LIMIT ?",
                (endpoint, limit),
            )
        return [(int(row[0]), str(row[1]), str(row[2])) for row in cur.fetchall()]

    def count(self) -> int:
        cur = self._conn.execute("SELECT COUNT(*) FROM pending_metrics")
        row = cur.fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------
    # Disaster recovery: rebuild the file if SQLite reports corruption.
    # ------------------------------------------------------------------
    def reset(self) -> None:
        logger.error("buffer_reset", db_path=self.db_path)
        self.close()
        try:
            os.remove(self.db_path)
        except FileNotFoundError:
            pass
        self.__init__(self.db_path, self.max_age_hours)  # type: ignore[misc]
