#!/usr/bin/env bash
# Instala la extensión en el shell. No hay daemon ni servicio: el shell ejecuta
# el ayudante mientras la extensión está activa.

set -euo pipefail

readonly EXT_DIR="${HOME}/.local/share/gnome-shell/extensions"
readonly UUID="token-bar@hexarevenant.github.io"

cd -- "$(dirname -- "$0")"

if ! command -v python3 >/dev/null; then
    echo "error: falta python3; el ayudante no puede leer las bases." >&2
    exit 1
fi

if ! fc-match -f '%{family[0]}' "Symbols Nerd Font" 2>/dev/null | grep -qx "Symbols Nerd Font"; then
    echo "aviso: falta «Symbols Nerd Font»; los iconos se verán como cuadraditos." >&2
fi

echo "==> extensión del panel en ${EXT_DIR}/${UUID}"
mkdir -p "${EXT_DIR}"

# Si alguna vez se instaló una copia con `gnome-extensions install`, hay un
# directorio real en ese camino y `ln -sfn` metería el enlace adentro. Se
# reemplaza solo ese uuid, nunca otro.
if [ -e "${EXT_DIR}/${UUID}" ] && [ ! -L "${EXT_DIR}/${UUID}" ]; then
    rm -rf -- "${EXT_DIR}/${UUID}"
fi

ln -sfn "$(pwd)/extension" "${EXT_DIR}/${UUID}"

# El shell solo relee el directorio de extensiones al iniciar sesión: sobre la
# marcha `gnome-extensions enable` no conoce el uuid todavía. Para que aparezca
# ya activa después de reiniciar, se anota en enabled-extensions.
enable_in_settings() {
    python3 - "${UUID}" <<'PY'
import ast, subprocess, sys

uuid = sys.argv[1]
value = subprocess.check_output(
    ['gsettings', 'get', 'org.gnome.shell', 'enabled-extensions'], text=True).strip()
items = ast.literal_eval(value) if value.startswith('[') else []
if uuid in items:
    print('    (ya figuraba en enabled-extensions)')
    raise SystemExit(0)

items.append(uuid)
rendered = '[%s]' % ', '.join("'%s'" % item.replace("'", "\\'") for item in items)
subprocess.check_call(['gsettings', 'set', 'org.gnome.shell', 'enabled-extensions', rendered])
print('    (anotada en enabled-extensions: queda activa al iniciar sesión)')
PY
}

if command -v gnome-extensions >/dev/null && gnome-extensions enable "${UUID}" 2>/dev/null; then
    echo "==> extensión habilitada"
else
    enable_in_settings
fi

echo
echo "Listo."
echo "  En la barra:    al iniciar sesión (el shell escanea su directorio una vez)."
echo "  Prueba rápida:  python3 \"$(pwd)/extension/helper/quota_stats.py\" --pretty"
