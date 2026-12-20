#!/usr/bin/env bash
# Carga la extensión en un gnome-shell --headless aparte (su propio bus D-Bus,
# sin tocar la sesión abierta) y reporta el estado real que da el shell.
#
#   ACTIVE  -> enable() corrió, el indicador se creó y los timers no lanzan
#   ERROR   -> el JS ERROR está en el log que se imprime al final
#
# Es la única forma de ver errores del código que solo existe para el shell:
# gjs -m no puede importar gnome-shell, y un syntax-check no ve, por ejemplo, una
# subclase de PanelMenu.Button sin GObject.registerClass.

set -uo pipefail

readonly UUID="token-bar@hexarevenant.github.io"
readonly LOG="/tmp/token-bar-carga.log"

cd -- "$(dirname -- "$0")/.."

echo "==> gnome-shell --headless"
timeout 60 dbus-run-session -- bash -c "
    TOKEN_BAR_TEST_MENU=1 gnome-shell --headless --wayland-display=wayland-token-bar-test > '${LOG}' 2>&1 &
    shell=\$!
    sleep 12
    gnome-extensions enable ${UUID}
    sleep 6
    gnome-extensions info ${UUID} 2>/dev/null | grep -E 'Activado|Estado'
    kill \$shell 2>/dev/null
" 2>/dev/null

echo "==> errores de la extensión en el log"
if grep -E "Extension ${UUID}|Tried to construct|JS ERROR|token-bar:" "${LOG}"; then
    echo
    echo "REVISAR: hay errores arriba (log completo: ${LOG})"
    exit 1
fi

echo "==> barra y menú desplegable"
if ! grep -q "token-bar-bar " "${LOG}" || ! grep -q "token-bar-menu items=" "${LOG}"; then
    echo "REVISAR: la barra o el menú no llegaron a dibujarse (log completo: ${LOG})"
    exit 1
fi
grep -E "token-bar-(bar|menu)" "${LOG}"

echo "sin errores"
