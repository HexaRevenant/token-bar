//! Valida el CSS de la barra y del menú fuera del shell.
//!
//! St deriva del parser de GTK, así que Gtk es un detector fiel de sintaxis.
//! Además cruza los nombres de clase: si indicator.js pide una clase que el CSS
//! no define, la barra pierde el aspecto y nada lo delata.
//!
//! Se ejecuta fuera del shell:  gjs -m test/stylesheet.test.js

import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk?version=3.0';
import System from 'system';

let failures = 0;
let total = 0;

function check(name, condition, detail = '') {
    total++;
    if (condition)
        return;
    failures++;
    printerr(`FAIL ${name}${detail ? `: ${detail}` : ''}`);
}

function read(relative) {
    const path = GLib.build_filenamev([repoRoot(), relative]);
    const [ok, bytes] = GLib.file_get_contents(path);
    return ok ? new TextDecoder().decode(bytes) : '';
}

/** La raíz del repo, calculada desde este archivo: el test no depende del cwd. */
function repoRoot() {
    const here = GLib.path_get_dirname(
        GLib.filename_from_uri(import.meta.url)[0]);
    return GLib.path_get_dirname(here);
}

Gtk.init_check([]);

const css = read('extension/stylesheet.css');

const provider = new Gtk.CssProvider();
const parseErrors = [];
provider.connect('parsing-error', (_provider, _section, error) => {
    parseErrors.push(error.message);
});

let loaded = true;
try {
    provider.load_from_data(new TextEncoder().encode(css));
} catch (e) {
    loaded = false;
    parseErrors.push(e.message);
}

check('stylesheet.css no tiene errores de sintaxis', parseErrors.length === 0,
    parseErrors.join(' | '));
check('stylesheet.css se carga entero', loaded);

// Las clases que usa el indicador, tomadas del propio JS: si alguien renombra
// una en un solo lado, esto falla.
const indicator = read('extension/lib/indicator.js');
const classes = [...indicator.matchAll(/'(token-bar-[a-z-]+)'/g)]
    .map(match => match[1]);
check('indicator.js usa clases del prefijo token-bar', classes.length >= 2,
    JSON.stringify(classes));

for (const name of [...new Set(classes)])
    check(`stylesheet.css define .${name}`, css.includes(`.${name}`));

for (const name of ['token-bar-icon', 'token-bar-label', 'token-bar-value'])
    check(`stylesheet.css define .${name}`, css.includes(`.${name}`));

check('stylesheet.css separa icono y texto con padding del icono',
    /\.token-bar-icon[^}]*\{[^}]*padding-right:\s*[1-9]\d*px/s.test(css));
check('stylesheet.css separa texto y valor con padding del texto',
    /\.token-bar-label[^}]*\{[^}]*padding-right:\s*[1-9]\d*px/s.test(css));
for (const name of ['opencode', 'openai']) {
    const path = GLib.build_filenamev([repoRoot(), 'extension', 'icons', `${name}.png`]);
    let bytes = null;
    try {
        const [ok, contents] = GLib.file_get_contents(path);
        bytes = ok ? contents : null;
    } catch {
        bytes = null;
    }
    check(`icons/${name}.png existe y es PNG`,
        bytes !== null && bytes.length > 8 &&
        bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47,
        bytes ? `bytes=${bytes.length}` : 'no existe');
}
check('stylesheet.css fija el ancho de la columna de valor',
    /\.token-bar-value\s*\{[^}]*min-width:\s*[1-9]\d*(?:\.\d+)?em/s.test(css));
check('stylesheet.css no usa spacing CSS (St 51 no lo aplica a StBoxLayout)',
    !/^\s*spacing\s*:/m.test(css));

printerr(`${total - failures}/${total} comprobaciones OK`);
System.exit(failures === 0 ? 0 : 1);
