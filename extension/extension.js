//! Extensión del shell: cuota restante de OpenCode Go y de OpenAI (Codex) en
//! la barra superior, con el detalle de cada ventana en el menú.
//!
//! No hay daemon: el propio shell ejecuta `helper/quota_stats.py` cada cinco
//! minutos y lee su JSON. El ayudante lee las credenciales locales (sin
//! imprimirlas) y consulta los endpoints oficiales de uso. Si falla una fuente,
//! la otra sigue funcionando y el menú muestra el error.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {TokenIndicator} from './lib/indicator.js';
import {formatGroups} from './lib/format.js';

// Las APIs de cuota se refrescan cada 5 minutos, como opencode-monitor.
const INTERVAL_MS = 5 * 60 * 1000;

export default class TokenBarExtension extends Extension {
    enable() {
        this._enabled = true;
        this._cancellable = new Gio.Cancellable();
        this._pending = null;
        this._lastWarning = null;

        this._indicator = new TokenIndicator(GLib.build_filenamev([this.path, 'icons']));
        this._indicator.connectRefresh(() => this._refresh());
        this._indicator.connectPrefs(() => this._openPrefs());
        // Caja derecha, a la izquierda del reloj y de los iconos del sistema:
        // la caja izquierda ya la ocupa monitor-bar y en 1920 px ambos juntos
        // comprimen las etiquetas.
        Main.panel.addToStatusArea(this.uuid, this._indicator, 0, 'right');
        this._indicator.setGroups(formatGroups(null));

        this._refresh();
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, INTERVAL_MS, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });

        this._startMenuProbe();
    }

    disable() {
        this._enabled = false;

        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = null;
        }

        if (this._probeTimer) {
            GLib.source_remove(this._probeTimer);
            this._probeTimer = null;
        }

        this._cancellable?.cancel();
        this._cancellable = null;

        if (this._pending) {
            try {
                this._pending.force_exit();
            } catch {
                // Ya había terminado.
            }
            this._pending = null;
        }

        this._indicator?.destroy();
        this._indicator = null;
        this._lastWarning = null;
    }

    _scriptPath() {
        return GLib.build_filenamev([this.path, 'helper', 'quota_stats.py']);
    }

    _openPrefs() {
        try {
            Gio.Subprocess.new(
                ['gnome-extensions', 'prefs', this.uuid],
                Gio.SubprocessFlags.NONE);
        } catch (e) {
            logError(e, 'token-bar: no pude abrir las preferencias');
            Main.notify('Token Bar', 'No pude abrir las preferencias');
        }
    }

    /** Hook de prueba para `test/carga.sh`: con TOKEN_BAR_TEST_MENU=1 dibuja el
     *  menú cuando llega la primera lectura y deja en el log las filas que se
     *  crearon. No llama a `menu.open()` porque el shell headless no puede
     *  tomar el puntero; dibujar es la parte que depende de PopupMenu. Sin la
     *  variable no hace nada. */
    _startMenuProbe() {
        if (!GLib.getenv('TOKEN_BAR_TEST_MENU'))
            return;

        let attempts = 0;
        this._probeTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1000, () => {
            if (!this._enabled || !this._indicator)
                return GLib.SOURCE_REMOVE;
            if (!this._indicator._stats && ++attempts < 10)
                return GLib.SOURCE_CONTINUE;

            this._probeTimer = null;
            const bar = this._indicator._labels
                .map((label, index) => `${label.text}=${this._indicator._values[index]
                    .map(value => value.text).join('·')}`)
                .join(' ');
            printerr(`token-bar-bar ${bar}`);

            this._indicator._renderMenu();
            const items = this._indicator.menu._getMenuItems();
            const rows = items.map(item => {
                if (!item.label)
                    return '---';
                const value = item.get_children().find(child =>
                    child !== item.label && typeof child.text === 'string');
                return value ? `${item.label.text}=${value.text}` : item.label.text;
            });
            printerr(`token-bar-menu items=${items.length} ${rows.join(' | ')}`);
            return GLib.SOURCE_REMOVE;
        });
    }

    /** Lanza el ayudante sin bloquear el shell. Si el anterior sigue en vuelo,
     *  espera a la próxima vuelta en vez de encadenar procesos. */
    _refresh() {
        if (!this._enabled || this._pending)
            return;

        let proc;
        try {
            proc = Gio.Subprocess.new(
                ['python3', '-B', this._scriptPath()],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        } catch (e) {
            this._apply(null, '', false, `no pude ejecutar python3: ${e.message}`);
            return;
        }

        this._pending = proc;
        proc.communicate_utf8_async(null, this._cancellable, (process, result) => {
            this._pending = null;
            if (!this._enabled)
                return;

            let stdout = null;
            let stderr = '';
            try {
                // GJS devuelve [éxito, stdout, stderr] de communicate_utf8_finish.
                [, stdout, stderr] = process.communicate_utf8_finish(result);
            } catch {
                stdout = null;
            }
            const ok = stdout !== null && process.get_successful();
            this._apply(stdout, stderr, ok, null);
        });
    }

    _apply(stdout, stderr, ok, spawnError) {
        if (!this._indicator)
            return;

        let stats = null;
        if (ok && stdout) {
            try {
                stats = JSON.parse(stdout);
            } catch {
                stats = null;
            }
        }

        if (!stats || typeof stats !== 'object') {
            const detail = spawnError ||
                (typeof stderr === 'string' ? stderr.trim().split('\n').pop() : '') ||
                'el ayudante no devolvió datos';
            if (detail !== this._lastWarning) {
                this._lastWarning = detail;
                console.warn(`token-bar: ${detail}`);
            }
            const message = 'sin lectura del ayudante';
            stats = {
                generatedAt: Date.now(),
                opencode: {available: false, error: message},
                openai: {available: false, error: message},
            };
        } else {
            this._lastWarning = null;
        }

        this._indicator.setGroups(formatGroups(stats));
        this._indicator.setStats(stats);
    }
}
