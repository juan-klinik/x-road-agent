"""Certificate state collector for the local Security Server.

Reads ``/api/v1/tokens`` from the Management REST API and walks the
``key.certificates[]`` lists, classifying each certificate as ``auth`` or
``sign`` based on the parent key's usage. The number of days remaining
until ``not_after`` is reported as a metric; full certificate metadata is
also queued in ``pending_certificates`` for the dedicated upsert endpoint.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from agent.collectors.base import BaseCollector
from agent.config import AgentSettings
from agent.models import CertificateInfo, Metric

TOKENS_PATH = "/api/v1/tokens"


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        # X-Road returns ISO 8601 with millis and 'Z'.
        cleaned = value.replace("Z", "+00:00")
        return datetime.fromisoformat(cleaned)
    except ValueError:
        return None


def _classify(usage: str | None) -> str | None:
    if not usage:
        return None
    u = usage.lower()
    if "auth" in u:
        return "auth"
    if "sign" in u:
        return "sign"
    return None


def _extract(payload: Any) -> list[tuple[str, dict]]:
    """Yield ``(cert_type, raw_cert_dict)`` tuples from the /tokens response.

    The function tolerates several shapes the X-Road API has used across
    versions: a top-level list of tokens, each with ``keys[].certificates[]``,
    or a flat list of certificates with their own ``usage`` attribute.
    """
    out: list[tuple[str, dict]] = []
    if isinstance(payload, list):
        tokens = payload
    elif isinstance(payload, dict) and isinstance(payload.get("tokens"), list):
        tokens = payload["tokens"]
    else:
        return out

    for token in tokens:
        if not isinstance(token, dict):
            continue
        for key in token.get("keys", []) or []:
            if not isinstance(key, dict):
                continue
            usage = _classify(key.get("usage") or key.get("key_usage"))
            for cert in key.get("certificates", []) or []:
                if isinstance(cert, dict):
                    cert_type = usage or _classify(cert.get("usage"))
                    if cert_type:
                        out.append((cert_type, cert))
    return out


class XRoadCertsCollector(BaseCollector):
    name = "xroad_certs"

    def __init__(self, settings: AgentSettings) -> None:
        super().__init__()
        self.settings = settings
        # The main loop drains this list each cycle and posts the entries
        # to /api/agent/certificates separately from the metric stream.
        self.pending_certificates: list[CertificateInfo] = []

    def _headers(self) -> dict[str, str]:
        if self.settings.ss_admin_api_key:
            return {
                "Authorization": (
                    f"X-Road-ApiKey token={self.settings.ss_admin_api_key}"
                )
            }
        return {}

    async def collect(self) -> list[Metric]:
        url = f"{self.settings.ss_admin_url.rstrip('/')}{TOKENS_PATH}"
        async with httpx.AsyncClient(
            verify=self.settings.ss_verify_ssl,
            timeout=self.settings.backend_timeout,
        ) as client:
            response = await client.get(url, headers=self._headers())
            response.raise_for_status()
            data = response.json()

        now = datetime.now(timezone.utc)
        metrics: list[Metric] = []
        # Track the smallest "days remaining" per cert_type so the dashboard
        # can colour the clinic card by its worst certificate.
        worst: dict[str, int] = {}

        for cert_type, raw in _extract(data):
            details = raw.get("certificate_details") or raw
            not_after = _parse_dt(details.get("not_after"))
            not_before = _parse_dt(details.get("not_before"))
            if not_after is None or not_before is None:
                continue

            days_left = max(0, (not_after - now).days)
            metric_name = (
                "cert_auth_days" if cert_type == "auth" else "cert_sign_days"
            )
            current = worst.get(metric_name)
            if current is None or days_left < current:
                worst[metric_name] = days_left

            self.pending_certificates.append(
                CertificateInfo(
                    cert_type=cert_type,
                    subject=str(details.get("subject_distinguished_name") or ""),
                    issuer=str(details.get("issuer_distinguished_name") or ""),
                    not_before=not_before,
                    not_after=not_after,
                    fingerprint=str(details.get("hash") or details.get("hash_sha256") or ""),
                )
            )

        for metric_name, days_left in worst.items():
            metrics.append(
                Metric(
                    metric_type=metric_name,
                    value=float(days_left),
                    metadata={"unit": "days"},
                )
            )

        return metrics
