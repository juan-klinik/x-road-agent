"""Shared pytest fixtures."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

# Make the agent settings construction tolerant of an absent prod env file.
os.environ.setdefault("XROAD_AGENT_ENV_FILE", "/dev/null")
os.environ.setdefault("XROAD_AGENT_CLINIC_CODE", "test-clinic")
os.environ.setdefault("XROAD_AGENT_AGENT_API_KEY", "test-key")
os.environ.setdefault("XROAD_AGENT_BACKEND_URL", "http://backend.test")

from agent.buffer import MetricBuffer  # noqa: E402
from agent.config import AgentSettings  # noqa: E402


@pytest.fixture
def tmp_buffer(tmp_path: Path) -> MetricBuffer:
    db = tmp_path / "buffer.db"
    buf = MetricBuffer(str(db), max_age_hours=1)
    yield buf
    buf.close()


@pytest.fixture
def mock_settings(tmp_path: Path) -> AgentSettings:
    return AgentSettings(
        clinic_code="ateneo",
        agent_api_key="test-key",
        backend_url="http://backend.test",
        backend_timeout=2,
        collect_interval=1,
        heartbeat_interval=1,
        ss_admin_url="https://ss.test:4000",
        fhir_base_url="http://fhir.test",
        buffer_db_path=str(tmp_path / "buffer.db"),
        buffer_max_age_hours=1,
    )
