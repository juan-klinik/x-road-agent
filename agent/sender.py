"""Outbound HTTP sender for the agent.

Responsibilities:
  * Build a single ``httpx.AsyncClient`` configured for the backend
    (timeout, optional CA bundle, optional mTLS client cert).
  * Send metrics, certificates and heartbeats with retry + backoff.
  * On final failure, persist metrics/certificates to the local buffer
    so a later cycle can retry.
  * On every cycle, drain the buffer before posting fresh data.
  * Heartbeats are NEVER buffered: a stale heartbeat is misleading.
"""
from __future__ import annotations

import json
from typing import Any, Sequence

import httpx
import structlog

from agent import __version__
from agent.buffer import MetricBuffer
from agent.config import AgentSettings
from agent.models import CertificateInfo, HeartbeatPayload, Metric

logger = structlog.get_logger(__name__)


METRICS_PATH = "/api/agent/metrics"
CERTIFICATES_PATH = "/api/agent/certificates"
HEARTBEAT_PATH = "/api/agent/heartbeat"

ENDPOINT_METRICS = "metrics"
ENDPOINT_CERTIFICATES = "certificates"


class MetricSender:
    """High-level wrapper around the agent's HTTP client + buffer."""

    def __init__(
        self,
        settings: AgentSettings,
        buffer: MetricBuffer,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.buffer = buffer

        verify: bool | str = True
        if settings.backend_ca_cert:
            verify = settings.backend_ca_cert

        cert: tuple[str, str] | str | None = None
        if settings.client_cert and settings.client_key:
            cert = (settings.client_cert, settings.client_key)
        elif settings.client_cert:
            cert = settings.client_cert

        client_kwargs: dict[str, Any] = {
            "base_url": settings.backend_url.rstrip("/"),
            "timeout": settings.backend_timeout,
            "headers": {
                "X-Agent-Key": settings.agent_api_key,
                "User-Agent": f"xroad-monitor-agent/{__version__}",
                "Content-Type": "application/json",
            },
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        else:
            client_kwargs["verify"] = verify
            if cert is not None:
                client_kwargs["cert"] = cert

        self._client = httpx.AsyncClient(**client_kwargs)

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------
    async def send_metrics(self, metrics: Sequence[Metric]) -> bool:
        if not metrics:
            return True
        payload = self._metrics_payload(metrics)
        ok = await self._post_with_retry(METRICS_PATH, payload)
        if not ok:
            self.buffer.add(ENDPOINT_METRICS, json.dumps(payload))
            logger.warning(
                "metrics_buffered", count=len(metrics), buffer_size=self.buffer.count()
            )
        return ok

    async def send_certificates(self, certificates: Sequence[CertificateInfo]) -> bool:
        if not certificates:
            return True
        payload = self._certificates_payload(certificates)
        ok = await self._post_with_retry(CERTIFICATES_PATH, payload)
        if not ok:
            self.buffer.add(ENDPOINT_CERTIFICATES, json.dumps(payload))
            logger.warning("certificates_buffered", count=len(certificates))
        return ok

    async def send_heartbeat(self, payload: HeartbeatPayload) -> bool:
        # Single attempt with the same retry helper, but never buffered:
        # an old heartbeat is worse than no heartbeat.
        return await self._post_with_retry(HEARTBEAT_PATH, payload.to_dict())

    async def flush_buffer(self, batch_size: int = 100) -> int:
        """Try to drain the buffer. Returns the number of rows successfully sent."""
        self.buffer.prune_old()
        sent = 0
        while True:
            batch = self.buffer.pop_batch(limit=batch_size)
            if not batch:
                break

            grouped: dict[str, list[tuple[int, dict]]] = {}
            for row_id, endpoint, raw in batch:
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    # Corrupt row — drop it so we don't loop forever.
                    self.buffer.delete([row_id])
                    continue
                grouped.setdefault(endpoint, []).append((row_id, payload))

            progress = False
            for endpoint, rows in grouped.items():
                path = self._endpoint_to_path(endpoint)
                if path is None:
                    self.buffer.delete([rid for rid, _ in rows])
                    continue
                row_ids = [rid for rid, _ in rows]
                # We send each buffered payload independently because each one
                # was already a complete batch when it was first persisted.
                ok_for_all = True
                for rid, payload in rows:
                    if not await self._post_with_retry(path, payload):
                        ok_for_all = False
                        break
                if ok_for_all:
                    self.buffer.delete(row_ids)
                    sent += len(row_ids)
                    progress = True
                else:
                    self.buffer.mark_failed(row_ids)
                    return sent  # bail out — backend still down

            if not progress:
                break

        return sent

    async def close(self) -> None:
        # Note: the buffer's lifecycle is owned by the caller (main loop), not
        # by the sender — closing the HTTP client must not invalidate it.
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _metrics_payload(self, metrics: Sequence[Metric]) -> dict[str, Any]:
        return {
            "clinic_code": self.settings.clinic_code,
            "agent_version": __version__,
            "metrics": [m.to_dict() for m in metrics],
        }

    def _certificates_payload(
        self, certificates: Sequence[CertificateInfo]
    ) -> dict[str, Any]:
        return {
            "clinic_code": self.settings.clinic_code,
            "certificates": [c.to_dict() for c in certificates],
        }

    @staticmethod
    def _endpoint_to_path(endpoint: str) -> str | None:
        if endpoint == ENDPOINT_METRICS:
            return METRICS_PATH
        if endpoint == ENDPOINT_CERTIFICATES:
            return CERTIFICATES_PATH
        return None

    async def _post_with_retry(self, path: str, payload: dict[str, Any]) -> bool:
        """POST with 3 attempts, exponential backoff (1s, 2s, 4s).

        Returns ``True`` on a 2xx response, ``False`` otherwise. Errors are
        logged at WARNING level — the caller decides whether to buffer.
        """
        import asyncio  # local to avoid loading at import time

        attempts = 3
        base_delay = 1.0

        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.post(path, json=payload)
            except httpx.HTTPError as exc:
                logger.warning(
                    "send_failed",
                    path=path,
                    attempt=attempt,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
            else:
                if 200 <= response.status_code < 300:
                    return True
                # 4xx is unlikely to fix itself by retrying — log and give up.
                if 400 <= response.status_code < 500:
                    logger.error(
                        "send_rejected",
                        path=path,
                        http_status=response.status_code,
                        body=response.text[:200],
                    )
                    return False
                logger.warning(
                    "send_server_error",
                    path=path,
                    attempt=attempt,
                    http_status=response.status_code,
                )

            if attempt < attempts:
                await asyncio.sleep(base_delay * (2 ** (attempt - 1)))

        return False
