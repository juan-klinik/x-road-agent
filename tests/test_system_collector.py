"""Sanity checks for the SystemCollector.

The collector reads /proc by default, which doesn't exist on macOS. We skip
the test in that case unless psutil is available.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.collectors import system as system_module
from agent.collectors.system import SystemCollector


@pytest.mark.asyncio
async def test_collect_returns_three_metrics() -> None:
    if not Path("/proc/stat").exists() and not system_module.HAS_PSUTIL:
        pytest.skip("/proc not available and psutil not installed")

    collector = SystemCollector()
    metrics = await collector.safe_collect()
    assert collector.last_status == "ok"
    metric_types = {m.metric_type for m in metrics}
    assert metric_types == {"cpu", "memory", "disk"}
    for m in metrics:
        assert 0.0 <= m.value <= 100.0
