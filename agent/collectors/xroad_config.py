"""Global configuration freshness collector.

X-Road clients pull a signed global configuration bundle from the central
server. The local Security Server stores it under
``/etc/xroad/globalconf/``. We report the age of the most recently modified
file in that tree as ``global_conf_age_seconds``. A growing value usually
means the SS has lost contact with the central server.
"""
from __future__ import annotations

import os
from pathlib import Path

from agent.collectors.base import BaseCollector, SkippedError
from agent.config import AgentSettings
from agent.models import Metric
from agent.utils import now_utc


class XRoadConfigCollector(BaseCollector):
    name = "xroad_config"

    def __init__(self, settings: AgentSettings) -> None:
        super().__init__()
        self.settings = settings

    async def collect(self) -> list[Metric]:
        path = Path(self.settings.ss_global_conf_path)
        if not path.exists():
            raise SkippedError(f"global conf path not found: {path}")

        latest_mtime = self._latest_mtime(path)
        if latest_mtime is None:
            raise SkippedError(f"no files under {path}")

        age_seconds = max(0.0, now_utc().timestamp() - latest_mtime)
        return [
            Metric(
                metric_type="global_conf_age_seconds",
                value=float(age_seconds),
                metadata={"path": str(path)},
            )
        ]

    @staticmethod
    def _latest_mtime(path: Path) -> float | None:
        if path.is_file():
            return path.stat().st_mtime
        latest: float | None = None
        for root, _dirs, files in os.walk(path):
            for fname in files:
                fpath = Path(root) / fname
                try:
                    mtime = fpath.stat().st_mtime
                except OSError:
                    continue
                if latest is None or mtime > latest:
                    latest = mtime
        return latest
