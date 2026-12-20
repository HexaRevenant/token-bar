#!/usr/bin/env bash
# Carga la extensión en un gnome-shell --headless aislado (directorio temporal,
# bus D-Bus propio, HOME/XDG y GSettings keyfile propios, sin red ni credenciales
# reales) y hace un clic real sobre el indicador con un puntero virtual.

set -euo pipefail

readonly UUID="token-bar@hexarevenant.github.io"
readonly PROBE_UUID="token-bar-probe@token-bar.test"

cd -- "$(dirname -- "$0")/.."
readonly ROOT="$PWD"
readonly BASE_TMP="${TMPDIR:-/tmp}"
TMP_DIR="$(mktemp -d "${BASE_TMP}/token-bar-carga.XXXXXX")"
readonly TMP_DIR
readonly LOG="${TMP_DIR}/shell.log"

cleanup() {
    if [[ -n "${TMP_DIR:-}" && "${TMP_DIR}" == "${BASE_TMP}/token-bar-carga."* ]]; then
        rm -rf -- "${TMP_DIR}"
    fi
}
trap cleanup EXIT INT TERM

mkdir -p "${TMP_DIR}/home" "${TMP_DIR}/config/glib-2.0/settings" \
    "${TMP_DIR}/data" "${TMP_DIR}/cache" "${TMP_DIR}/state" \
    "${TMP_DIR}/runtime" "${TMP_DIR}/tmp"
chmod 700 "${TMP_DIR}/runtime"

readonly EXT_DIR="${TMP_DIR}/data/gnome-shell/extensions"
mkdir -p "${EXT_DIR}"
cp -a "${ROOT}/extension" "${EXT_DIR}/${UUID}"

# Ayudante falso: solo devuelve el fixture, sin credenciales ni red.
cp "${ROOT}/test/fixtures/quota.json" "${TMP_DIR}/quota.json"
cat > "${EXT_DIR}/${UUID}/helper/quota_stats.py" <<'PY'
import os
import pathlib
import sys

sys.stdout.write(pathlib.Path(os.environ['TOKEN_BAR_FIXTURE']).read_text(encoding='utf-8'))
PY

# Extensión de prueba que hace el clic real y comprueba el menú.
readonly PROBE_DIR="${EXT_DIR}/${PROBE_UUID}"
mkdir -p "${PROBE_DIR}"
cp "${ROOT}/test/popup-probe.js" "${PROBE_DIR}/extension.js"
cat > "${PROBE_DIR}/metadata.json" <<JSON
{
  "uuid": "${PROBE_UUID}",
  "name": "Token Bar Smoke Probe",
  "description": "Prueba aislada del clic del menú de token-bar",
  "shell-version": ["51"],
  "version": 1
}
JSON

cat > "${TMP_DIR}/config/glib-2.0/settings/keyfile" <<EOF
[org/gnome/shell]
enabled-extensions=['${UUID}', '${PROBE_UUID}']
EOF

export HOME="${TMP_DIR}/home"
export XDG_CONFIG_HOME="${TMP_DIR}/config"
export XDG_DATA_HOME="${TMP_DIR}/data"
export XDG_CACHE_HOME="${TMP_DIR}/cache"
export XDG_STATE_HOME="${TMP_DIR}/state"
export XDG_RUNTIME_DIR="${TMP_DIR}/runtime"
export TMPDIR="${TMP_DIR}/tmp"
export GSETTINGS_BACKEND=keyfile
export LC_ALL=C.UTF-8
export LANG=C.UTF-8
export TZ=UTC
export WAYLAND_DISPLAY="wayland-token-bar-smoke"
export TOKEN_BAR_FIXTURE="${TMP_DIR}/quota.json"
export TOKEN_BAR_LOG="${LOG}"
export NO_AT_BRIDGE=1
unset TOKEN_BAR_TEST_MENU

echo "==> gnome-shell --headless aislado"
set +e
timeout 90 dbus-run-session -- bash -c '
    set -uo pipefail
    env -u TOKEN_BAR_TEST_MENU gnome-shell --headless --virtual-monitor=1280x720 \
        --wayland-display="${WAYLAND_DISPLAY}" > "${TOKEN_BAR_LOG}" 2>&1 &
    shell=$!
    cleanup_shell() {
        kill "${shell}" 2>/dev/null || true
        wait "${shell}" 2>/dev/null || true
    }
    trap cleanup_shell EXIT HUP INT TERM

    deadline=$((SECONDS + 60))
    while [ "${SECONDS}" -lt "${deadline}" ]; do
        if grep -qE "token-bar-probe (ok|FAIL)" "${TOKEN_BAR_LOG}"; then
            break
        fi
        if ! kill -0 "${shell}" 2>/dev/null; then
            break
        fi
        sleep 0.1
    done
    gnome-extensions info "$1" 2>/dev/null | grep -iE "Activado|Estado|Enabled|State" || true
    if grep -q "token-bar-probe ok" "${TOKEN_BAR_LOG}"; then
        exit 0
    fi
    exit 1
' _ "${UUID}" 2>/dev/null
shell_status=$?
set -e

if (( shell_status != 0 )); then
    echo "REVISAR: el shell aislado falló (código ${shell_status})"
    if [[ -s "${LOG}" ]]; then
        grep -E "token-bar|JS ERROR|Extension ${UUID}|Tried to construct" "${LOG}" | tail -80 || true
    fi
    exit 1
fi

echo "==> errores de la extensión en el log"
if grep -E "Extension ${UUID}|Tried to construct|JS ERROR|token-bar:" "${LOG}"; then
    echo
    echo "REVISAR: hay errores arriba"
    grep -E "token-bar|JS ERROR" "${LOG}" | tail -40 || true
    exit 1
fi

echo "==> barra, clic y menú desplegable"
if grep -q "token-bar-probe FAIL" "${LOG}"; then
    echo "REVISAR: la prueba del clic falló"
    grep -E "token-bar" "${LOG}" | tail -60
    exit 1
fi
if ! grep -qF "token-bar-bar OpenCode=75%·40%·90% OpenAI=96%" "${LOG}"; then
    echo "REVISAR: la barra no mostró el fixture esperado"
    grep -E "token-bar" "${LOG}" | tail -60
    exit 1
fi
if ! grep -q "token-bar-menu items=" "${LOG}" || \
    ! grep -q "token-bar-menu-open open=true" "${LOG}" || \
    ! grep -q "token-bar-menu-reopen open=true" "${LOG}" || \
    ! grep -q "token-bar-probe ok" "${LOG}"; then
    echo "REVISAR: el clic no abrió (o no reabrió) el menú"
    grep -E "token-bar" "${LOG}" | tail -60
    exit 1
fi
grep -E "token-bar-(bar|preclick|click|menu|closed|probe)" "${LOG}"

echo "sin errores"
