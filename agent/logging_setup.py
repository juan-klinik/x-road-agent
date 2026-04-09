"""Structured JSON logging via structlog (mirrors the backend convention)."""
from __future__ import annotations

import logging
import sys

import structlog


def configure_logging(level_name: str, clinic_code: str) -> None:
    """Configure root logging + structlog and bind clinic_code in context."""
    level = getattr(logging, level_name.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Every log line will carry clinic_code automatically.
    structlog.contextvars.bind_contextvars(clinic_code=clinic_code)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
