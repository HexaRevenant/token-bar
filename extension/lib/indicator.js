/** El botón de la barra: un grupo por proveedor (icono, nombre y porcentaje
 *  restante) y un menú desplegable con todas las ventanas de cuota.
 *
 *  Cada grupo es un St.BoxLayout con tres labels, como en monitor-bar: el icono
 *  va en «Symbols Nerd Font», el texto nombra al proveedor y el valor usa la
 *  fuente del panel. El aire entre ellos y entre grupos lo fija stylesheet.css.
 *
 *  La barra muestra el porcentaje restante de la ventana más ajustada; el menú
 *  se arma con `menuSections` a partir del último JSON del ayudante. Mientras
 *  el menú está abierto, cada lectura nueva lo vuelve a dibujar. El valor cambia
 *  de color según el nivel (aviso / peligro).
 */

import Clutter from 'gi://Clutter';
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
const LEVEL_CLASSES = ['token-bar-level-warn', 'token-bar-level-danger'];

// `GObject.registerClass` es obligatorio: una subclase de `PanelMenu.Button` sin
// registrar no tiene GType y el shell falla al crearla.
export const TokenIndicator = GObject.registerClass(
class TokenIndicator extends PanelMenu.Button {
    constructor() {
        // Con menú (el último argumento en false): un clic abre el detalle.
        super(0.0, 'Cuota de OpenCode Go y OpenAI', false);

        this._box = new St.BoxLayout({y_align: Clutter.ActorAlign.CENTER});
        this.add_child(this._box);

        this._separators = [];
        this._icons = [];
        this._labels = [];
        this._values = [];
        this._lastGroups = null;
        this._stats = null;
        this._refreshHandler = null;

        this.menu.connect('open-state-changed', (_menu, open) => {
            if (!open)
                return;
            // Solo dibuja la última lectura: abrir el menú no consulta las APIs.
            this._renderMenu();
        });
    }

    /** El dueño de la extensión registra aquí qué hacer al pedir un refresco. */
    connectRefresh(handler) {
        this._refreshHandler = handler;
    }

    /** Recibe los grupos de `formatGroups` ({icon, label, value}). Si cambió la
     *  cantidad, rearma los hijos; si no, solo reescribe lo que cambió. */
    setGroups(groups) {
        const list = (groups ?? []).filter(group =>
            group && typeof group.icon === 'string' && group.icon !== '' &&
            typeof group.label === 'string' && group.label !== '' &&
            typeof group.value === 'string' && group.value !== '');
        if (!this._box)
            return;

        this._lastGroups = list;

        if (this._icons.length !== list.length)
            this._rebuild(list);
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
            const icon = this._icons[index];
            const label = this._labels[index];
            const value = this._values[index];
            if (icon && icon.text !== group.icon)
                icon.text = group.icon;
            if (label && label.text !== group.label)
                label.text = group.label;
            if (value && value.text !== group.value)
                value.text = group.value;
            if (value)
                this._applyLevel(value, group.level);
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

    _rebuild(list) {
        for (const child of this._box.get_children())
            child.destroy();

        this._separators = [];
        this._icons = [];
        this._labels = [];
        this._values = [];

        for (let index = 0; index < list.length; index++) {
            if (index > 0) {
                const separator = new St.Label({
                    text: SEPARATOR,
                    style_class: SEPARATOR_CLASS,
                    y_align: Clutter.ActorAlign.CENTER,
                });
                this._box.add_child(separator);
                this._separators.push(separator);
            }

            const group = new St.BoxLayout({
                style_class: GROUP_CLASS,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const icon = new St.Label({
                text: list[index].icon,
                style_class: ICON_CLASS,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const label = new St.Label({
                text: list[index].label,
                style_class: LABEL_CLASS,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const value = new St.Label({
                text: list[index].value,
                style_class: VALUE_CLASS,
                y_align: Clutter.ActorAlign.CENTER,
            });
            this._applyLevel(value, list[index].level);
            group.add_child(icon);
            group.add_child(label);
            group.add_child(value);
            this._box.add_child(group);

            this._icons.push(icon);
            this._labels.push(label);
            this._values.push(value);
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

                const header = new PopupMenu.PopupMenuItem(section.title, {reactive: false});
                header.add_style_class_name('token-bar-section');
                this.menu.addMenuItem(header);

                if (section.error) {
                    this._addNote(section.error, 'token-bar-error');
                    continue;
                }

                for (const row of section.rows)
                    this._addRow(row);
            }

            this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            const updated = formatTime(this._stats.generatedAt);
            if (updated)
                this._addNote(`Actualizado ${updated}`);
        }

        const refresh = new PopupMenu.PopupMenuItem('Actualizar ahora');
        refresh.connect('activate', () => this._refreshHandler?.());
        this.menu.addMenuItem(refresh);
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
        this._lastGroups = null;
        this._stats = null;
        this._refreshHandler = null;
        this._separators = [];
        this._icons = [];
        this._labels = [];
        this._values = [];
        super.destroy();
    }
});
