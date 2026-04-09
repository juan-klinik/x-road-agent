"""Liveness probe for the local Geclisa FHIR endpoints.

CRITICAL DESIGN RULE
====================
This collector MUST NOT cause any real patient data to be processed, logged
or persisted. It only verifies that the endpoints respond at all.

Therefore:

* The /Patient probe is a search by a *fictitious* identifier (configurable).
  We expect HTTP 404 OR a Bundle with ``total == 0`` / ``entry == []``.
  Receiving a populated Bundle is treated as a *failure* (probably a
  misconfigured ``XROAD_AGENT_FHIR_TEST_DOCUMENT``) and the value goes to
  0.0 with a WARNING log — but we never write the body anywhere.
* The /IPS probe targets a randomised, obviously-fake patient id and
  expects 404.
* Only ``http_status`` and ``elapsed_ms`` ever land in metric metadata —
  never response bodies, headers or query strings beyond the test id.
"""
from __future__ import annotations

import secrets
import time

import httpx
import structlog

from agent.collectors.base import BaseCollector
from agent.config import AgentSettings
from agent.models import Metric

logger = structlog.get_logger(__name__)


# Status codes that indicate "endpoint alive, behaved correctly":
HEALTHY_STATUSES = {404}


def _bundle_is_empty(body: object) -> bool:
    """Return True if the parsed JSON looks like an empty FHIR Bundle.

    The check is intentionally narrow: anything we cannot positively classify
    as empty is treated as data. We never inspect resource bodies.
    """
    if not isinstance(body, dict):
        return False
    if body.get("resourceType") != "Bundle":
        return False
    total = body.get("total")
    if isinstance(total, int) and total == 0:
        return True
    entry = body.get("entry")
    if entry == [] or entry is None:
        return True
    return False


class FhirHealthCollector(BaseCollector):
    name = "fhir_health"

    def __init__(self, settings: AgentSettings) -> None:
        super().__init__()
        self.settings = settings

    async def collect(self) -> list[Metric]:
        async with httpx.AsyncClient(
            timeout=self.settings.fhir_timeout,
        ) as client:
            patient_metric = await self._probe_patient(client)
            ips_metric = await self._probe_ips(client)
        return [patient_metric, ips_metric]

    async def _probe_patient(self, client: httpx.AsyncClient) -> Metric:
        url = f"{self.settings.fhir_base_url.rstrip('/')}/Patient"
        params = {"identifier": self.settings.fhir_test_document}
        return await self._probe(client, "fhir_patient", url, params=params)

    async def _probe_ips(self, client: httpx.AsyncClient) -> Metric:
        # The id is randomised so the call is obviously a probe and cannot
        # collide with any real patient identifier.
        fake_id = f"agent-probe-{secrets.token_hex(8)}"
        url = f"{self.settings.fhir_base_url.rstrip('/')}/IPS/{fake_id}"
        return await self._probe(client, "fhir_ips", url)

    async def _probe(
        self,
        client: httpx.AsyncClient,
        metric_type: str,
        url: str,
        params: dict[str, str] | None = None,
    ) -> Metric:
        started = time.monotonic()
        ok = 0.0
        status_code: int | None = None
        error: str | None = None

        try:
            response = await client.get(url, params=params)
            status_code = response.status_code
            if status_code in HEALTHY_STATUSES:
                ok = 1.0
            elif 200 <= status_code < 300:
                # 2xx might still be acceptable IF the endpoint correctly
                # returned an empty Bundle. We never store the body itself.
                try:
                    body = response.json()
                except ValueError:
                    body = None
                if _bundle_is_empty(body):
                    ok = 1.0
                else:
                    # Real-looking data — log a config warning, never the body.
                    logger.warning(
                        "fhir_probe_returned_data",
                        metric_type=metric_type,
                        http_status=status_code,
                        hint=(
                            "Probe got a non-empty response. Verify "
                            "XROAD_AGENT_FHIR_TEST_DOCUMENT is fictitious."
                        ),
                    )
                    ok = 0.0
            else:
                ok = 0.0
        except Exception as exc:  # noqa: BLE001
            error = type(exc).__name__

        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        metadata: dict[str, object] = {"response_time_ms": elapsed_ms}
        if status_code is not None:
            metadata["http_status"] = status_code
        if error:
            metadata["error"] = error

        return Metric(metric_type=metric_type, value=ok, metadata=metadata)
