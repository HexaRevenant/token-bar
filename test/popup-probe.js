//! Prueba aislada de `test/carga.sh`: espera el fixture en token-bar, hace clic
//! real con puntero virtual y comprueba apertura, contenido y reapertura del menú.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const TOKEN_UUID = 'token-bar@hexarevenant.github.io';
const EXPECTED_BAR = 'OpenCode=75%·40%·90% OpenAI=96%';
const EXPECTED_FILL_WIDTHS = [210, 112, 252, 269];
const EXPECTED_ACTIONS = ['Actualizar ahora', 'Configurar credenciales…'];
const EXPECTED_TEXTS = [
    'Cuota restante', 'OpenCode Go', 'OpenAI · Codex',
    'Últimas 5 horas', '75% restante', 'Se restablece 20 dic 15:30',
    'Semanal', '40% restante', 'Se restablece 23 dic 00:00 · Estado: rate-limited',
    'Mensual', '90% restante', '96% restante', 'Se restablece 21 dic 08:30',
    'Créditos', '12', 'Reinicios de cuota', '2 aplicables / 3 disponibles',
    'Actualizado 12:25:07', ...EXPECTED_ACTIONS,
];

const collect = (actor, predicate, out = []) => {
    if (predicate(actor)) out.push(actor);
    for (const child of actor.get_children?.() ?? []) collect(child, predicate, out);
    return out;
};

function barText(indicator) {
    return indicator._labels.map((label, i) => `${label.text}=${indicator._values[i]
        .map(v => v.text).join('·')}`).join(' ');
}

function insist(condition, message) {
    if (!condition) throw new Error(message);
}

export default class TokenBarProbeExtension extends Extension {
    enable() {
        this._enabled = true;
        this._timer = this._wake = this._pointer = null;
        this._run().catch(error => {
            if (this._enabled) printerr(`token-bar-probe FAIL ${error.message}`);
        });
    }

    disable() {
        this._enabled = false;
        if (this._timer) GLib.source_remove(this._timer);
        this._timer = null;
        const wake = this._wake;
        this._wake = null;
        wake?.();
        this._pointer = null;
    }

    _sleep(ms) {
        return new Promise(resolve => {
            if (!this._enabled) return resolve();
            this._wake = resolve;
            this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
                this._timer = null;
                this._wake = null;
                resolve();
                return GLib.SOURCE_REMOVE;
            });
        });
    }

    async _waitFor(description, predicate, timeoutMs = 3000) {
        const deadline = GLib.get_monotonic_time() + timeoutMs * 1000;
        while (this._enabled) {
            if (predicate()) return;
            if (GLib.get_monotonic_time() >= deadline)
                throw new Error(`tiempo agotado: ${description}`);
            await this._sleep(50);
        }
        throw new Error('prueba deshabilitada');
    }

    async _waitIndicator() {
        let indicator = null, last = '', stable = 0;
        await this._waitFor('indicador con el fixture y geometría estable', () => {
            indicator = Main.panel?.statusArea?.[TOKEN_UUID];
            const loaded = indicator?.menu && indicator.mapped && indicator._labels?.length &&
                indicator._values?.length &&
                indicator._values.every(vs => vs.every(v => v.text !== '—'));
            if (!loaded) { last = ''; stable = 0; return false; }
            const [x, y] = indicator.get_transformed_position();
            const [w, h] = indicator.get_transformed_size();
            const sig = `${x.toFixed(2)},${y.toFixed(2)},${w.toFixed(2)},${h.toFixed(2)}`;
            if (!(w > 0 && h > 0) || sig !== last) { last = sig; stable = 0; return false; }
            return ++stable >= 3;
        }, 20000);
        return indicator;
    }

    async _click(label, indicator) {
        const [x, y] = indicator.get_transformed_position();
        const [width, height] = indicator.get_transformed_size();
        insist(width > 0 && height > 0, `el indicador no tiene tamaño para ${label}`);
        const [cx, cy] = [x + width / 2, y + height / 2];
        printerr(`token-bar-click mode=pointer label=${label} x=${cx.toFixed(2)} y=${cy.toFixed(2)} size=${width.toFixed(2)}x${height.toFixed(2)}`);
        this._pointer.notify_absolute_motion(GLib.get_monotonic_time(), cx, cy);
        await this._sleep(100);
        this._pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.PRESSED);
        await this._sleep(100);
        this._pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.RELEASED);
        await this._sleep(150);
    }

    _verifyMenu(menu, label, items) {
        const labels = collect(menu.actor, a => a instanceof St.Label).map(a => a.text);
        const missing = EXPECTED_TEXTS.filter(text => !labels.includes(text));
        insist(!missing.length, `faltan textos en el menú (${label}): ${missing.join(' | ')}`);
        const actions = EXPECTED_ACTIONS.filter(action => !items.some(item => item.label?.text === action && item.reactive));
        insist(!actions.length, `faltan acciones activas en el menú (${label}): ${actions.join(' | ')}`);
        const byClass = name => collect(menu.actor,
            a => a instanceof St.Widget && a.has_style_class_name(name));
        const meters = byClass('token-bar-meter');
        const fills = byClass('token-bar-meter-fill');
        const widths = fills.map(a => Math.round(a.get_width()));
        const outerDims = meters.map(a => `${Math.round(a.get_width())}x${Math.round(a.get_height())}`);
        printerr(`token-bar-menu-detail label=${label} texts=${labels.length} meters=${meters.length} fills=${fills.length} fillWidths=${widths.join(',')} outerDims=${outerDims.join(',')}`);
        insist(fills.length === EXPECTED_FILL_WIDTHS.length, `se esperaban ${EXPECTED_FILL_WIDTHS.length} medidores (${label}), hay ${fills.length}`);
        insist(JSON.stringify(widths) === JSON.stringify(EXPECTED_FILL_WIDTHS), `anchos de medidor inesperados (${label}): ${widths.join(',')}`);
        insist(meters.length === fills.length && meters.every(a => Math.round(a.get_width()) === 280 && Math.round(a.get_height()) === 6),
            `medidores con tamaño inesperado (${label}): ${outerDims.join(',')}`);
    }

    async _testClick(label, marker, indicator) {
        await this._click(label, indicator);
        const menu = indicator.menu;
        await this._waitFor(`apertura ${label}`, () => menu.isOpen && menu.actor.mapped && menu.actor.get_transformed_size().every(v => v > 0));
        const [width, height] = menu.actor.get_transformed_size();
        printerr(`${marker} open=${menu.isOpen} mapped=${menu.actor.mapped} width=${width.toFixed(1)} height=${height.toFixed(1)}`);
        const items = menu._getMenuItems();
        const rows = items.map(item => {
            if (!item.label) return '---';
            const value = item.get_children().find(c => c !== item.label && typeof c.text === 'string');
            return value ? `${item.label.text}=${value.text}` : item.label.text;
        });
        printerr(`token-bar-menu items=${items.length} ${rows.join(' | ')}`);
        this._verifyMenu(menu, label, items);
        menu.close({animate: false});
        await this._waitFor(`cierre ${label}`, () => !menu.isOpen && !menu.actor.visible, 2000);
        printerr(`token-bar-closed open=${menu.isOpen} visible=${menu.actor.visible} mapped=${menu.actor.mapped}`);
    }

    async _run() {
        const indicator = await this._waitIndicator();
        const menu = indicator.menu;
        const bar = barText(indicator);
        printerr(`token-bar-bar ${bar}`);
        insist(bar === EXPECTED_BAR, `barra inesperada: ${bar}`);
        insist(!menu.isOpen, 'el menú ya estaba abierto antes del primer clic');
        printerr(`token-bar-preclick open=${menu.isOpen} mapped=${menu.actor.mapped} items=${menu._getMenuItems().length}`);
        const seat = global.stage.get_context().get_backend().get_default_seat();
        insist(seat, 'sin default_seat');
        this._pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        insist(this._pointer, 'create_virtual_device devolvió null');
        await this._testClick('primer clic', 'token-bar-menu-open', indicator);
        await this._testClick('reapertura', 'token-bar-menu-reopen', indicator);
        printerr('token-bar-probe ok');
    }
}
