"""Agent configuration loaded from environment / config.env file."""
from __future__ import annotations

import os

from pydantic_settings import BaseSettings, SettingsConfigDict

# Default location of the production config file. Override with
# XROAD_AGENT_ENV_FILE for development.
DEFAULT_ENV_FILE = "/etc/xroad-monitor-agent/config.env"


class AgentSettings(BaseSettings):
    """All runtime settings for the monitoring agent.

    Values come from (lowest to highest precedence):
      1. /etc/xroad-monitor-agent/config.env (or XROAD_AGENT_ENV_FILE override)
      2. Process environment variables prefixed with XROAD_AGENT_
    """

    model_config = SettingsConfigDict(
        env_prefix="XROAD_AGENT_",
        env_file=os.environ.get("XROAD_AGENT_ENV_FILE", DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # === Identity ===
    clinic_code: str
    agent_api_key: str

    # === Backend ===
    backend_url: str
    backend_timeout: int = 10

    # === Cadence ===
    collect_interval: int = 60
    heartbeat_interval: int = 30

    # === Local Security Server ===
    ss_admin_url: str = "https://localhost:4000"
    ss_admin_api_key: str = ""
    ss_verify_ssl: bool = False
    ss_global_conf_path: str = "/etc/xroad/globalconf"

    # === FHIR ===
    fhir_base_url: str = "http://localhost:8080"
    fhir_test_document: str = "00000000"
    fhir_timeout: int = 5

    # === Buffer ===
    buffer_db_path: str = "/var/lib/xroad-monitor-agent/buffer.db"
    buffer_max_age_hours: int = 24

    # === TLS to backend ===
    backend_ca_cert: str = ""
    client_cert: str = ""
    client_key: str = ""

    # === Logging ===
    log_level: str = "INFO"
