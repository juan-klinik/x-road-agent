"""Host metrics: CPU, memory and disk usage of the local machine.

Reads /proc directly so we don't pull psutil as a hard dependency. If psutil
is installed it is used as a more accurate fallback (and it makes the agent
runnable on macOS for development).
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from agent.collectors.base import BaseCollector
from agent.models import Metric

try:  # pragma: no cover - exercised when the optional dep is present
    import psutil  # type: ignore[import-untyped]

    HAS_PSUTIL = True
except ImportError:  # pragma: no cover
    HAS_PSUTIL = False


PROC_STAT = Path("/proc/stat")
PROC_MEMINFO = Path("/proc/meminfo")


def _read_cpu_times() -> tuple[int, int]:
    """Return ``(idle, total)`` jiffies from /proc/stat."""
    line = PROC_STAT.read_text().splitlines()[0]
    fields = line.split()
    # ['cpu', user, nice, system, idle, iowait, irq, softirq, steal, guest, guest_nice]
    values = [int(x) for x in fields[1:]]
    idle = values[3]
    total = sum(values)
    return idle, total


async def _proc_cpu_percent() -> float:
    idle1, total1 = _read_cpu_times()
    await asyncio.sleep(0.1)
    idle2, total2 = _read_cpu_times()
    delta_idle = idle2 - idle1
    delta_total = total2 - total1
    if delta_total <= 0:
        return 0.0
    used = delta_total - delta_idle
    return max(0.0, min(100.0, (used / delta_total) * 100.0))


def _proc_memory_percent() -> float:
    info: dict[str, int] = {}
    for line in PROC_MEMINFO.read_text().splitlines():
        key, _, rest = line.partition(":")
        if not rest:
            continue
        parts = rest.strip().split()
        if not parts:
            continue
        try:
            info[key] = int(parts[0])
        except ValueError:
            continue
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable")
    if available is None:
        # Older kernels: approximate via MemFree + Buffers + Cached.
        available = (
            info.get("MemFree", 0)
            + info.get("Buffers", 0)
            + info.get("Cached", 0)
        )
    if total <= 0:
        return 0.0
    used = total - available
    return max(0.0, min(100.0, (used / total) * 100.0))


def _disk_percent(path: str = "/") -> float:
    stat = os.statvfs(path)
    total = stat.f_blocks
    free = stat.f_bavail
    if total <= 0:
        return 0.0
    used = total - free
    return max(0.0, min(100.0, (used / total) * 100.0))


class SystemCollector(BaseCollector):
    """CPU / memory / disk percentages of the host."""

    name = "system"

    async def collect(self) -> list[Metric]:
        if HAS_PSUTIL:
            cpu = await asyncio.to_thread(psutil.cpu_percent, 0.1)
            memory = float(psutil.virtual_memory().percent)
            disk = float(psutil.disk_usage("/").percent)
        else:
            cpu = await _proc_cpu_percent()
            memory = _proc_memory_percent()
            disk = _disk_percent("/")

        return [
            Metric(metric_type="cpu", value=float(cpu)),
            Metric(metric_type="memory", value=float(memory)),
            Metric(metric_type="disk", value=float(disk)),
        ]
