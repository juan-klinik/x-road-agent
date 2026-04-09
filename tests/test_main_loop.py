"""Smoke test for the main collect loop with all components mocked."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agent.buffer import MetricBuffer
from agent.collectors.base import BaseCollector
from agent.config import AgentSettings
from agent.main import collect_loop, heartbeat_loop
from agent.models import Metric
from agent.sender import MetricSender


class StubCollector(BaseCollector):
    name = "stub"

    async def collect(self) -> list[Metric]:
        return [Metric(metric_type="cpu", value=42.0)]


@pytest.mark.asyncio
async def test_one_cycle_then_stop(
    mock_settings: AgentSettings, tmp_buffer: MetricBuffer
) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return httpx.Response(200, json={"status": "ok", "received": 1})

    sender = MetricSender(mock_settings, tmp_buffer, transport=httpx.MockTransport(handler))
    collectors: list[BaseCollector] = [StubCollector()]
    stop = asyncio.Event()

    # Use a very short interval so the loop can run once and stop.
    mock_settings.collect_interval = 1
    mock_settings.heartbeat_interval = 1

    collect_task = asyncio.create_task(
        collect_loop(mock_settings, collectors, sender, stop)
    )
    heartbeat_task = asyncio.create_task(
        heartbeat_loop(mock_settings, collectors, sender, 0.0, stop)
    )

    await asyncio.sleep(0.3)  # let one cycle happen
    stop.set()

    for task in (collect_task, heartbeat_task):
        try:
            await asyncio.wait_for(task, timeout=2)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
    await sender.close()

    assert "/api/agent/metrics" in requests
    assert "/api/agent/heartbeat" in requests
    assert collectors[0].last_status == "ok"
