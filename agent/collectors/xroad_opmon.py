"""Operational monitoring collector.

The X-Road Operational Monitoring daemon (xroad-opmonitor) exposes a SOAP
API; some installations also enable a JSON wrapper through the Management
REST API. We try a couple of common paths and skip silently if none answer
— operational monitoring is not enabled in every clinic and that is OK.
"""
from __future__ import annotations

from typing import Any

import httpx

from agent.collectors.base import BaseCollector, SkippedError
from agent.config import AgentSettings
from agent.models import Metric

# Best-effort path. If your X-Road version exposes opmon under a different
# route, override SS_ADMIN_URL or extend this list.
OPMON_PATHS = (
    "/api/v1/opmonitor/health",
    "/api/v1/diagnostics/operational-monitoring",
)


def _extract_counts(payload: Any) -> tuple[int | None, int | None]:
    """Try to find request/error counts in a few common shapes."""
    if not isinstance(payload, dict):
        return None, None
    requests = (
        payload.get("requests")
        or payload.get("request_count")
        or payload.get("totalRequests")
    )
    errors = (
        payload.get("errors")
        or payload.get("error_count")
        or payload.get("failedRequests")
    )

    def _to_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    return _to_int(requests), _to_int(errors)


class XRoadOpmonCollector(BaseCollector):
    name = "xroad_opmon"

    def __init__(self, settings: AgentSettings) -> None:
        super().__init__()
        self.settings = settings

    def _headers(self) -> dict[str, str]:
        if self.settings.ss_admin_api_key:
            return {
                "Authorization": (
                    f"X-Road-ApiKey token={self.settings.ss_admin_api_key}"
                )
            }
        return {}

    async def collect(self) -> list[Metric]:
        async with httpx.AsyncClient(
            verify=self.settings.ss_verify_ssl,
            timeout=self.settings.backend_timeout,
        ) as client:
            for path in OPMON_PATHS:
                url = f"{self.settings.ss_admin_url.rstrip('/')}{path}"
                try:
                    response = await client.get(url, headers=self._headers())
                except httpx.HTTPError:
                    continue
                if response.status_code == 404:
                    continue
                if response.status_code >= 500:
                    continue
                try:
                    data = response.json()
                except ValueError:
                    continue
                requests, errors = _extract_counts(data)
                if requests is None and errors is None:
                    continue
                metrics: list[Metric] = []
                if requests is not None:
                    metrics.append(
                        Metric(metric_type="opmon_requests", value=float(requests))
                    )
                if errors is not None:
                    metrics.append(
                        Metric(metric_type="opmon_errors", value=float(errors))
                    )
                return metrics

        raise SkippedError("operational monitoring not available")
