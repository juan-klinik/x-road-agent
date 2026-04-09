"""Abstract base class for all collectors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

import structlog

from agent.models import Metric

logger = structlog.get_logger(__name__)

CollectorStatus = Literal["ok", "error", "skipped", "pending"]


class BaseCollector(ABC):
    """Common interface + error isolation for all collectors.

    Subclasses define:
      - ``name`` (class attribute) — short identifier reported in heartbeats
      - ``async def collect()`` — actual collection logic, may raise

    The main loop should call :meth:`safe_collect` instead of :meth:`collect`
    to ensure that one collector's failure never breaks the cycle.
    """

    name: str = "base"

    def __init__(self) -> None:
        self.last_status: CollectorStatus = "pending"
        self.last_error: str | None = None

    @abstractmethod
    async def collect(self) -> list[Metric]:
        """Produce metrics for this collection cycle."""

    async def safe_collect(self) -> list[Metric]:
        try:
            metrics = await self.collect()
        except SkippedError as exc:
            self.last_status = "skipped"
            self.last_error = str(exc) or None
            logger.info("collector_skipped", collector=self.name, reason=str(exc))
            return []
        except Exception as exc:  # noqa: BLE001
            self.last_status = "error"
            self.last_error = str(exc)
            logger.warning(
                "collector_failed",
                collector=self.name,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return []
        else:
            self.last_status = "ok"
            self.last_error = None
            return metrics


class SkippedError(Exception):
    """Raise from ``collect()`` to mark this cycle as skipped (not error)."""
