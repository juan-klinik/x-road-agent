"""Tests for the MetricSender (success path, retry/buffer fallback, flush)."""
from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from agent.buffer import MetricBuffer
from agent.config import AgentSettings
from agent.models import HeartbeatPayload, Metric
from agent.sender import MetricSender


def _sender(
    settings: AgentSettings, buffer: MetricBuffer, transport: httpx.MockTransport
) -> MetricSender:
    return MetricSender(settings, buffer, transport=transport)


@pytest.mark.asyncio
async def test_send_metrics_success(
    mock_settings: AgentSettings, tmp_buffer: MetricBuffer
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "ok", "received": 1})

    sender = _sender(mock_settings, tmp_buffer, httpx.MockTransport(handler))
    try:
        ok = await sender.send_metrics([Metric(metric_type="cpu", value=12.0)])
    finally:
        await sender.close()

    assert ok is True
    assert tmp_buffer.count() == 0
    assert seen[0].url.path == "/api/agent/metrics"
    assert seen[0].headers["X-Agent-Key"] == "test-key"


@pytest.mark.asyncio
async def test_send_metrics_failure_buffers(
    mock_settings: AgentSettings, tmp_buffer: MetricBuffer
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "down"})

    sender = _sender(mock_settings, tmp_buffer, httpx.MockTransport(handler))
    try:
        ok = await sender.send_metrics([Metric(metric_type="cpu", value=12.0)])
    finally:
        await sender.close()

    assert ok is False
    assert tmp_buffer.count() == 1


@pytest.mark.asyncio
async def test_flush_buffer_drains_after_recovery(
    mock_settings: AgentSettings, tmp_buffer: MetricBuffer
) -> None:
    fail_handler = lambda req: httpx.Response(503)  # noqa: E731
    success_handler = lambda req: httpx.Response(200, json={"status": "ok"})  # noqa: E731

    # 1. First sender fails -> payload is buffered.
    sender_fail = _sender(mock_settings, tmp_buffer, httpx.MockTransport(fail_handler))
    try:
        await sender_fail.send_metrics([Metric(metric_type="cpu", value=1.0)])
    finally:
        await sender_fail.close()
    assert tmp_buffer.count() == 1

    # 2. New sender succeeds -> flush_buffer drains.
    sender_ok = _sender(
        mock_settings, tmp_buffer, httpx.MockTransport(success_handler)
    )
    try:
        flushed = await sender_ok.flush_buffer()
    finally:
        await sender_ok.close()

    assert flushed >= 1
    assert tmp_buffer.count() == 0


@pytest.mark.asyncio
async def test_send_heartbeat_is_not_buffered(
    mock_settings: AgentSettings, tmp_buffer: MetricBuffer
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    sender = _sender(mock_settings, tmp_buffer, httpx.MockTransport(handler))
    payload = HeartbeatPayload(
        clinic_code="ateneo",
        agent_version="0.1.0",
        uptime_seconds=1.0,
        collectors_status={"system": "ok"},
        timestamp=datetime.now(timezone.utc),
    )
    try:
        ok = await sender.send_heartbeat(payload)
    finally:
        await sender.close()

    assert ok is False
    assert tmp_buffer.count() == 0  # never buffered
