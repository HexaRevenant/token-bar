/** El botón de la barra: un grupo por proveedor (icono, nombre y cada ventana
 *  con su porcentaje restante) y un menú desplegable con el detalle.
 *
 *  Cada grupo es un St.BoxLayout: logo del proveedor (PNG en extension/icons/),
 *  nombre y, por cada ventana, su etiqueta corta (H, S, M…) y el valor. El aire
 *  entre labels y entre grupos lo fija stylesheet.css.
 *
 *  La barra se arma con `formatGroups` y el menú con `menuSections`, ambos a
 *  partir del último JSON del ayudante. Mientras el menú está abierto, cada
 *  lectura nueva lo vuelve a dibujar. Cada valor cambia de color según su nivel
 *  (aviso / peligro).
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {SEPARATOR, formatTime, menuSections} from './format.js';

const GROUP_CLASS = 'token-bar-group';
const ICON_CLASS = 'token-bar-icon';
const LABEL_CLASS = 'token-bar-label';
const VALUE_CLASS = 'token-bar-value';
const SEPARATOR_CLASS = 'token-bar-separator';
const TAG_CLASS = 'token-bar-window-tag';
const DOT_CLASS = 'token-bar-dot';
const DOT_TEXT = '·';
// 14 px: los logos llenan todo el PNG, así que a 16 se veían más altos que los
// iconos simbólicos del sistema (13-15 px visibles).
const ICON_SIZE = 14;
const MENU_ICON_SIZE = 16;
const METER_WIDTH = 280;
const METER_HEIGHT = 6;
const LEVEL_CLASSES = ['token-bar-level-warn', 'token-bar-level-danger'];

// `GObject.registerClass` es obligatorio: una subclase de `PanelMenu.Button` sin
// registrar no tiene GType y el shell falla al crearla.
export const TokenIndicator = GObject.registerClass(
class TokenIndicator extends PanelMenu.Button {
    constructor(iconDir = null) {
        // Con menú (el último argumento en false): un clic abre el detalle.
        super(0.0, 'Cuota de OpenCode Go y OpenAI', false);

        this._iconDir = iconDir;
        this._box = new St.BoxLayout({y_align: Clutter.ActorAlign.CENTER});
        this.add_child(this._box);

        this._labels = [];
        this._values = [];
        this._signature = null;
        this._stats = null;
        this._refreshHandler = null;
        this._prefsHandler = null;

        this.menu.connect('open-state-changed', (_menu, open) => {
            if (!open)
                return;
            // Solo dibuja la última lectura: abrir el menú no consulta las APIs.
            this._renderMenu();
        });

        // PopupMenu.open() no emite open-state-changed si el menú está vacío
        // (GNOME 51 lo corta con isEmpty()). Dibuja el estado inicial para que
        // el primer clic pueda abrirlo y disparar el redibujo con las lecturas.
        this._renderMenu();
    }

    /** El dueño de la extensión registra aquí qué hacer al pedir un refresco. */
    connectRefresh(handler) {
        this._refreshHandler = handler;
    }

    /** El dueño de la extensión registra aquí qué hacer al abrir las preferencias. */
    connectPrefs(handler) {
        this._prefsHandler = handler;
    }

    /** Recibe los grupos de `formatGroups`: {icon, label, windows:[{tag,value,
     *  level}]}. Si cambia la forma (grupos, ventanas o etiquetas), rearma los
     *  hijos; si no, solo reescribe valores y niveles. */
    setGroups(groups) {
        const list = (groups ?? []).filter(group =>
            group && typeof group.icon === 'string' && group.icon !== '' &&
            typeof group.label === 'string' && group.label !== '' &&
            Array.isArray(group.windows) && group.windows.length > 0 &&
            group.windows.every(window =>
                window && typeof window.value === 'string' && window.value !== ''));
        if (!this._box)
            return;

        const signature = list
            .map(group => `${group.label}:${group.windows.map(window => window.tag ?? '').join(',')}`)
            .join('|');
        if (signature !== this._signature)
            this._rebuild(list, signature);
        else
            this._write(list);
    }

    /** Guarda la última lectura. Si el menú está abierto, lo redibuja. */
    setStats(stats) {
        this._stats = stats;
        if (this.menu.isOpen)
            this._renderMenu();
    }

    _write(list) {
        list.forEach((group, index) => {
            const values = this._values[index] ?? [];
            group.windows.forEach((window, position) => {
                const label = values[position];
                if (!label)
                    return;
                if (label.text !== window.value)
                    label.text = window.value;
                this._applyLevel(label, window.level);
            });
        });
    }

    _applyLevel(label, level) {
        for (const name of LEVEL_CLASSES)
            label.remove_style_class_name(name);
        if (level === 'warn')
            label.add_style_class_name('token-bar-level-warn');
        else if (level === 'danger')
            label.add_style_class_name('token-bar-level-danger');
    }

    _rebuild(list, signature) {
        for (const child of this._box.get_children())
            child.destroy();

        this._signature = signature;
        this._labels = [];
        this._values = [];

        for (let index = 0; index < list.length; index++) {
            if (index > 0) {
                this._box.add_child(new St.Label({
                    text: SEPARATOR,
                    style_class: SEPARATOR_CLASS,
                    y_align: Clutter.ActorAlign.CENTER,
                }));
            }

            const group = new St.BoxLayout({
                style_class: GROUP_CLASS,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const icon = new St.Icon({
                style_class: ICON_CLASS,
                icon_size: ICON_SIZE,
                y_align: Clutter.ActorAlign.CENTER,
            });
            if (this._iconDir) {
                const path = GLib.build_filenamev([this._iconDir, `${list[index].icon}.png`]);
                icon.set_gicon(Gio.FileIcon.new(Gio.File.new_for_path(path)));
            }
            group.add_child(icon);
            const label = new St.Label({
                text: list[index].label,
                style_class: LABEL_CLASS,
                y_align: Clutter.ActorAlign.CENTER,
            });
            group.add_child(label);
            this._labels.push(label);

            const values = [];
            list[index].windows.forEach((window, position) => {
                if (position > 0) {
                    group.add_child(new St.Label({
                        text: DOT_TEXT,
                        style_class: DOT_CLASS,
                        y_align: Clutter.ActorAlign.CENTER,
                    }));
                }
                if (window.tag) {
                    group.add_child(new St.Label({
                        text: window.tag,
                        style_class: TAG_CLASS,
                        y_align: Clutter.ActorAlign.CENTER,
                    }));
                }
                const value = new St.Label({
                    text: window.value,
                    style_class: VALUE_CLASS,
                    y_align: Clutter.ActorAlign.CENTER,
                });
                this._applyLevel(value, window.level);
                group.add_child(value);
                values.push(value);
            });
            this._values.push(values);
            this._box.add_child(group);
        }
    }

    // --- Menú ---------------------------------------------------------------

    _renderMenu() {
        this.menu.removeAll();

        const title = new PopupMenu.PopupMenuItem('Cuota restante', {reactive: false});
        title.add_style_class_name('token-bar-title');
        this.menu.addMenuItem(title);

        if (!this._stats) {
            this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            this._addNote('Esperando la primera lectura…');
        } else {
            for (const section of menuSections(this._stats)) {
                this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
                this._addSectionHeader(section);

                if (section.error) {
                    this._addNote(section.error, 'token-bar-error');
                    continue;
                }

                for (const window of section.windows)
                    this._addWindow(window);
                for (const extra of section.extras)
                    this._addRow(extra);
            }

            this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            const updated = formatTime(this._stats.generatedAt);
            if (updated)
                this._addNote(`Actualizado ${updated}`);
        }

        const refresh = new PopupMenu.PopupMenuItem('Actualizar ahora');
        refresh.connect('activate', () => this._refreshHandler?.());
        this.menu.addMenuItem(refresh);

        const prefs = new PopupMenu.PopupMenuItem('Configurar credenciales…');
        prefs.connect('activate', () => this._prefsHandler?.());
        this.menu.addMenuItem(prefs);
    }

    _addSectionHeader(section) {
        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        const box = new St.BoxLayout({y_align: Clutter.ActorAlign.CENTER});

        if (this._iconDir) {
            const path = GLib.build_filenamev([this._iconDir, `${section.icon}.png`]);
            box.add_child(new St.Icon({
                style_class: 'token-bar-menu-logo',
                icon_size: MENU_ICON_SIZE,
                gicon: Gio.FileIcon.new(Gio.File.new_for_path(path)),
                y_align: Clutter.ActorAlign.CENTER,
            }));
        }

        box.add_child(new St.Label({
            text: section.title,
            style_class: 'token-bar-menu-header',
            y_align: Clutter.ActorAlign.CENTER,
        }));
        item.add_child(box);
        this.menu.addMenuItem(item);
    }

    _addWindow(window) {
        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        const box = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'token-bar-window',
            x_expand: true,
        });

        const top = new St.BoxLayout({x_expand: true});
        const label = new St.Label({
            text: window.label,
            style_class: 'token-bar-window-label',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        const percent = new St.Label({
            text: `${window.percent} restante`,
            style_class: 'token-bar-window-percent',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._applyLevel(percent, window.level);
        top.add_child(label);
        top.add_child(percent);
        box.add_child(top);

        const remaining = Math.max(0, Math.min(100, window.remaining));
        const outer = new St.Widget({
            style_class: 'token-bar-meter',
            width: METER_WIDTH,
            height: METER_HEIGHT,
        });
        const fill = new St.Widget({
            style_class: 'token-bar-meter-fill',
            width: Math.max(2, Math.round(METER_WIDTH * remaining / 100)),
            height: METER_HEIGHT,
        });
        if (window.level === 'warn')
            fill.add_style_class_name('token-bar-meter-warn');
        else if (window.level === 'danger')
            fill.add_style_class_name('token-bar-meter-danger');
        else
            fill.add_style_class_name('token-bar-meter-ok');
        outer.add_child(fill);
        box.add_child(outer);

        const metaParts = [];
        if (window.resets)
            metaParts.push(`Se restablece ${window.resets}`);
        if (window.status)
            metaParts.push(`Estado: ${window.status}`);
        if (metaParts.length > 0) {
            box.add_child(new St.Label({
                text: metaParts.join(' · '),
                style_class: 'token-bar-window-meta',
            }));
        }

        item.add_child(box);
        this.menu.addMenuItem(item);
    }

    _addRow(row) {
        const item = new PopupMenu.PopupMenuItem(row.label, {reactive: false});
        if (row.label && item.label)
            item.label.x_expand = true;

        const value = new St.Label({
            text: row.value,
            style_class: 'token-bar-menu-value',
            y_align: Clutter.ActorAlign.CENTER,
        });
        if (row.kind === 'detail') {
            item.add_style_class_name('token-bar-breakdown');
            value.add_style_class_name('token-bar-subvalue');
        }
        item.add_child(value);
        this.menu.addMenuItem(item);
    }

    _addNote(text, extraClass = null) {
        const item = new PopupMenu.PopupMenuItem(text, {reactive: false});
        item.add_style_class_name('token-bar-note');
        if (extraClass)
            item.add_style_class_name(extraClass);
        this.menu.addMenuItem(item);
    }

    destroy() {
        this._box = null;
        this._iconDir = null;
        this._signature = null;
        this._stats = null;
        this._refreshHandler = null;
        this._prefsHandler = null;
        this._labels = [];
        this._values = [];
        super.destroy();
    }
});
