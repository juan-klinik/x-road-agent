"""Internal data models for transport.

These dataclasses serialize directly to the JSON wire format expected by the
backend. The backend's Pydantic schemas accept the field name ``metadata`` for
metric extras (see ``app/schemas/metric.py``); we use the same name here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent.utils import iso_utc, now_utc


@dataclass
class Metric:
    """A single time-series sample produced by a collector."""

    metric_type: str
    value: float
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=now_utc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_type": self.metric_type,
            "value": float(self.value),
            "timestamp": iso_utc(self.timestamp),
            "metadata": dict(self.metadata),
        }


@dataclass
class CertificateInfo:
    """An X-Road token certificate (auth or sign)."""

    cert_type: str  # "auth" | "sign"
    subject: str
    issuer: str
    not_before: datetime
    not_after: datetime
    fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "cert_type": self.cert_type,
            "subject": self.subject,
            "issuer": self.issuer,
            "not_before": iso_utc(self.not_before),
            "not_after": iso_utc(self.not_after),
            "fingerprint": self.fingerprint,
        }


@dataclass
class HeartbeatPayload:
    """Liveness signal sent periodically to the backend."""

    clinic_code: str
    agent_version: str
    uptime_seconds: float
    collectors_status: dict[str, str]
    timestamp: datetime = field(default_factory=now_utc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clinic_code": self.clinic_code,
            "agent_version": self.agent_version,
            "uptime_seconds": round(self.uptime_seconds, 3),
            "collectors_status": dict(self.collectors_status),
            "timestamp": iso_utc(self.timestamp),
        }
