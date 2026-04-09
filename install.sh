#!/usr/bin/env bash
#
# X-Road Monitoring Agent installer.
#
# Idempotent: safe to re-run for upgrades. Does NOT auto-start the service —
# the operator must edit /etc/xroad-monitor-agent/config.env first.
#
# Usage:
#   sudo bash install.sh
#
set -euo pipefail

INSTALL_DIR="/opt/xroad-monitor-agent"
CONFIG_DIR="/etc/xroad-monitor-agent"
DATA_DIR="/var/lib/xroad-monitor-agent"
SERVICE_NAME="xroad-monitor-agent"
SERVICE_USER="xroad-monitor"
SERVICE_FILE="${SERVICE_NAME}.service"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

require_root() {
    if [[ "${EUID}" -ne 0 ]]; then
        echo "ERROR: must be run as root (try: sudo bash $0)" >&2
        exit 1
    fi
}

require_python() {
    if ! command -v python3 >/dev/null 2>&1; then
        echo "ERROR: python3 is required but not installed" >&2
        exit 1
    fi
    local version
    version="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    local major minor
    major="${version%.*}"
    minor="${version#*.}"
    if (( major < 3 || (major == 3 && minor < 11) )); then
        echo "ERROR: Python 3.11+ required (found ${version})" >&2
        exit 1
    fi
}

ensure_user() {
    if id "${SERVICE_USER}" >/dev/null 2>&1; then
        echo "[user] ${SERVICE_USER} already exists — skipping"
    else
        echo "[user] creating system user ${SERVICE_USER}"
        useradd --system --no-create-home --shell /usr/sbin/nologin "${SERVICE_USER}"
    fi
}

ensure_dirs() {
    echo "[dirs] creating ${INSTALL_DIR}, ${CONFIG_DIR}, ${DATA_DIR}"
    install -d -m 0755 "${INSTALL_DIR}"
    install -d -m 0750 -o root -g "${SERVICE_USER}" "${CONFIG_DIR}"
    install -d -m 0750 -o "${SERVICE_USER}" -g "${SERVICE_USER}" "${DATA_DIR}"
}

copy_code() {
    echo "[code] copying agent sources to ${INSTALL_DIR}"
    # Use rsync if available for nicer diff handling, otherwise cp -a.
    if command -v rsync >/dev/null 2>&1; then
        rsync -a --delete \
            --exclude '.git' \
            --exclude '__pycache__' \
            --exclude 'tests' \
            --exclude '*.egg-info' \
            --exclude 'venv' \
            "${SOURCE_DIR}/agent" "${SOURCE_DIR}/pyproject.toml" \
            "${INSTALL_DIR}/"
    else
        rm -rf "${INSTALL_DIR}/agent"
        cp -a "${SOURCE_DIR}/agent" "${INSTALL_DIR}/agent"
        cp -a "${SOURCE_DIR}/pyproject.toml" "${INSTALL_DIR}/pyproject.toml"
    fi
    chown -R root:root "${INSTALL_DIR}/agent" "${INSTALL_DIR}/pyproject.toml"
}

ensure_venv() {
    if [[ ! -d "${INSTALL_DIR}/venv" ]]; then
        echo "[venv] creating virtualenv"
        python3 -m venv "${INSTALL_DIR}/venv"
    fi
    echo "[venv] installing dependencies"
    "${INSTALL_DIR}/venv/bin/pip" install --upgrade pip >/dev/null
    "${INSTALL_DIR}/venv/bin/pip" install --quiet "${INSTALL_DIR}"
}

ensure_config() {
    if [[ -f "${CONFIG_DIR}/config.env" ]]; then
        echo "[config] ${CONFIG_DIR}/config.env exists — leaving in place"
    else
        echo "[config] installing template config.env"
        install -m 0640 -o root -g "${SERVICE_USER}" \
            "${SOURCE_DIR}/config.env.example" \
            "${CONFIG_DIR}/config.env"
    fi
}

install_unit() {
    echo "[systemd] installing ${SERVICE_FILE}"
    install -m 0644 "${SOURCE_DIR}/${SERVICE_FILE}" "/etc/systemd/system/${SERVICE_FILE}"
    systemctl daemon-reload
    systemctl enable "${SERVICE_NAME}" >/dev/null
}

print_next_steps() {
    cat <<EOF

================================================================
  X-Road Monitoring Agent installed.
================================================================

Next steps:

  1. Edit the configuration file:
       sudo \$EDITOR ${CONFIG_DIR}/config.env

     At minimum, set:
       XROAD_AGENT_CLINIC_CODE
       XROAD_AGENT_AGENT_API_KEY
       XROAD_AGENT_BACKEND_URL
       XROAD_AGENT_SS_ADMIN_URL
       XROAD_AGENT_FHIR_BASE_URL

  2. Start the service:
       sudo systemctl start ${SERVICE_NAME}

  3. Watch the logs:
       sudo journalctl -u ${SERVICE_NAME} -f

The agent will NOT access patient data. It only collects technical
metrics (host CPU/RAM/disk, X-Road health, certificates, FHIR
endpoint reachability) and ships them to the central backend.

EOF
}

main() {
    require_root
    require_python
    ensure_user
    ensure_dirs
    copy_code
    ensure_venv
    ensure_config
    install_unit
    print_next_steps
}

main "$@"
