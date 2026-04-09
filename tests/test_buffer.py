"""Tests for the persistent SQLite buffer."""
from __future__ import annotations

import json
import time
from pathlib import Path

from agent.buffer import MetricBuffer


def test_add_pop_delete_roundtrip(tmp_buffer: MetricBuffer) -> None:
    payload = json.dumps({"hello": "world"})
    row_id = tmp_buffer.add("metrics", payload)
    assert row_id > 0
    assert tmp_buffer.count() == 1

    rows = tmp_buffer.pop_batch()
    assert len(rows) == 1
    rid, endpoint, raw = rows[0]
    assert endpoint == "metrics"
    assert json.loads(raw) == {"hello": "world"}

    # pop_batch is non-destructive
    assert tmp_buffer.count() == 1
    tmp_buffer.delete([rid])
    assert tmp_buffer.count() == 0


def test_persistence_across_instances(tmp_path: Path) -> None:
    db = tmp_path / "buffer.db"
    a = MetricBuffer(str(db), max_age_hours=1)
    a.add("metrics", json.dumps({"x": 1}))
    a.close()

    b = MetricBuffer(str(db), max_age_hours=1)
    try:
        assert b.count() == 1
    finally:
        b.close()


def test_mark_failed_increments_retry_count(tmp_buffer: MetricBuffer) -> None:
    rid = tmp_buffer.add("metrics", "{}")
    tmp_buffer.mark_failed([rid])
    tmp_buffer.mark_failed([rid])
    cur = tmp_buffer._conn.execute(
        "SELECT retry_count FROM pending_metrics WHERE id = ?", (rid,)
    )
    row = cur.fetchone()
    assert row[0] == 2


def test_prune_old_removes_expired(tmp_path: Path) -> None:
    db = tmp_path / "buffer.db"
    buf = MetricBuffer(str(db), max_age_hours=0)  # everything is "old"
    try:
        buf.add("metrics", "{}")
        # tiny sleep so the cutoff string is strictly greater
        time.sleep(0.01)
        removed = buf.prune_old()
        assert removed == 1
        assert buf.count() == 0
    finally:
        buf.close()


def test_pop_batch_filters_by_endpoint(tmp_buffer: MetricBuffer) -> None:
    tmp_buffer.add("metrics", "{}")
    tmp_buffer.add("certificates", "{}")
    rows = tmp_buffer.pop_batch(endpoint="certificates")
    assert len(rows) == 1
    assert rows[0][1] == "certificates"
