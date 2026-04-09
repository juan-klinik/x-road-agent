"""Health probe of the local X-Road Security Server.

Hits the Management REST API on port 4000 (typically) and reports a binary
``ss_health`` metric. The exact endpoint path is encapsulated in
``HEALTH_PATH`` so a sysadmin can override it without touching call sites.
"""
from __future__ import annotations

import time

import httpx

from agent.collectors.base import BaseCollector
from agent.config import AgentSettings
from agent.models import Metric

# X-Road v7.x: GET /api/v1/system/version returns a small JSON with the SS
# version. It requires the API key header. There is no guaranteed unauthenticated
# health endpoint, so we treat any 2xx response as "alive".
HEALTH_PATH = "/api/v1/system/version"


class XRoadHealthCollector(BaseCollector):
    name = "xroad_health"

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
        url = f"{self.settings.ss_admin_url.rstrip('/')}{HEALTH_PATH}"
        started = time.monotonic()
        status_code: int | None = None
        version: str | None = None
        ok = 0.0
        error: str | None = None

        try:
            async with httpx.AsyncClient(
                verify=self.settings.ss_verify_ssl,
                timeout=self.settings.backend_timeout,
            ) as client:
                response = await client.get(url, headers=self._headers())
                status_code = response.status_code
                if 200 <= response.status_code < 300:
                    ok = 1.0
                    try:
                        body = response.json()
                        if isinstance(body, dict):
                            version = body.get("info") or body.get("version")
                    except ValueError:
                        version = None
        except Exception as exc:  # noqa: BLE001
            error = str(exc)

        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)

        metadata: dict[str, object] = {"response_time_ms": elapsed_ms}
        if status_code is not None:
            metadata["http_status"] = status_code
        if version:
            metadata["version"] = version
        if error:
            metadata["error"] = error

        return [
            Metric(metric_type="ss_health", value=ok, metadata=metadata),
            Metric(
                metric_type="response_time_ms",
                value=float(elapsed_ms),
                metadata={"target": "ss_health"},
            ),
        ]
