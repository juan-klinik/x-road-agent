"""Small helpers shared across the agent."""
from __future__ import annotations

import asyncio
import functools
from datetime import datetime, timezone
from typing import Awaitable, Callable, TypeVar

import structlog

logger = structlog.get_logger(__name__)

T = TypeVar("T")


def now_utc() -> datetime:
    """Timezone-aware UTC ``datetime`` (preferred over ``utcnow``)."""
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    """Format ``dt`` as an ISO 8601 string in UTC.

    Naive datetimes are assumed to already be in UTC.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def async_retry(
    attempts: int = 3,
    base_delay: float = 1.0,
) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    """Retry an async callable with exponential backoff (1s, 2s, 4s, ...).

    The wrapped callable is called up to ``attempts`` times. The delay before
    attempt ``n`` (1-indexed) is ``base_delay * 2 ** (n - 1)``. The last
    exception is re-raised after the final failed attempt.
    """

    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        @functools.wraps(func)
        async def wrapper(*args: object, **kwargs: object) -> T:
            last_exc: Exception | None = None
            for attempt in range(1, attempts + 1):
                try:
                    return await func(*args, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if attempt == attempts:
                        break
                    delay = base_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "retrying",
                        func=func.__name__,
                        attempt=attempt,
                        delay=delay,
                        error=str(exc),
                    )
                    await asyncio.sleep(delay)
            assert last_exc is not None  # for type checkers
            raise last_exc

        return wrapper

    return decorator
