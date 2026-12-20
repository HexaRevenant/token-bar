import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

function credentialsPath() {
    const override = GLib.getenv('TOKEN_BAR_CREDENTIALS');
    if (override)
        return override;
    const configHome = GLib.getenv('XDG_CONFIG_HOME') ||
        GLib.build_filenamev([GLib.get_home_dir(), '.config']);
    return GLib.build_filenamev([configHome, 'token-bar', 'credentials.json']);
}

function readCredentials() {
    try {
        const [ok, contents] = GLib.file_get_contents(credentialsPath());
        if (!ok)
            return {};
        const parsed = JSON.parse(new TextDecoder().decode(contents));
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed))
            return parsed;
    } catch {
        // Sin archivo o JSON inválido: se usan las credenciales de opencode/Codex.
    }
    return {};
}

function writeCredentials(data) {
    const path = credentialsPath();
    const dir = GLib.path_get_dirname(path);
    if (GLib.mkdir_with_parents(dir, 0o700) !== 0)
        throw new Error('no pude crear el directorio de configuración');
    const file = Gio.File.new_for_path(path);
    file.replace_contents(
        new TextEncoder().encode(`${JSON.stringify(data, null, 2)}\n`),
        null,
        false,
        Gio.FileCreateFlags.REPLACE_DESTINATION | Gio.FileCreateFlags.PRIVATE,
        null);
}

function storedString(config, field) {
    const value = config[field];
    return typeof value === 'string' ? value : '';
}

export default class TokenBarPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const initial = readCredentials();

        const statusLabel = new Gtk.Label({wrap: true, xalign: 0});
        statusLabel.set_hexpand(true);
        const setStatus = text => statusLabel.set_text(text);

        const page = new Adw.PreferencesPage();

        const credentialsGroup = new Adw.PreferencesGroup({
            title: 'Credenciales manuales',
            description: 'Si dejas un campo vacío se usan las credenciales guardadas por opencode o Codex.',
        });

        const opencodeEntry = new Gtk.PasswordEntry();
        opencodeEntry.width_chars = 28;
        opencodeEntry.valign = Gtk.Align.CENTER;
        opencodeEntry.set_text(storedString(initial, 'opencodeGoKey'));
        const opencodeRow = new Adw.ActionRow({
            title: 'Clave de OpenCode Go',
            subtitle: 'opencode.ai/go',
        });
        opencodeRow.add_suffix(opencodeEntry);
        credentialsGroup.add(opencodeRow);

        const openaiEntry = new Gtk.PasswordEntry();
        openaiEntry.width_chars = 28;
        openaiEntry.valign = Gtk.Align.CENTER;
        openaiEntry.set_text(storedString(initial, 'openaiAccessToken'));
        const openaiRow = new Adw.ActionRow({
            title: 'Token de acceso de OpenAI',
        });
        openaiRow.add_suffix(openaiEntry);
        credentialsGroup.add(openaiRow);

        const accountEntry = new Gtk.Entry();
        accountEntry.width_chars = 28;
        accountEntry.valign = Gtk.Align.CENTER;
        accountEntry.set_text(storedString(initial, 'openaiAccountId'));
        const accountRow = new Adw.ActionRow({
            title: 'ID de cuenta de OpenAI',
            subtitle: 'Opcional; se necesita si pegas un token de OpenAI a mano',
        });
        accountRow.add_suffix(accountEntry);
        credentialsGroup.add(accountRow);

        const loginGroup = new Adw.PreferencesGroup({
            title: 'Iniciar sesión',
            description: 'El inicio de sesión de OpenAI usa el comando oficial `codex login`: abre la página de OpenAI en el navegador y guarda la sesión. Al terminar, pulsa «Actualizar ahora» en el menú de la barra.',
        });

        const loginButton = new Gtk.Button({label: 'Iniciar sesión'});
        loginButton.valign = Gtk.Align.CENTER;
        loginButton.connect('clicked', () => {
            const codexPath = GLib.find_program_in_path('codex');
            if (!codexPath) {
                setStatus('No encontré el comando `codex` en PATH; instálalo o pega un token arriba.');
                return;
            }
            try {
                Gio.Subprocess.new(
                    [codexPath, 'login'], Gio.SubprocessFlags.NONE);
            } catch (e) {
                setStatus(`No pude ejecutar \`codex login\`: ${e.message}`);
                return;
            }
            setStatus('Se abrió la página de OpenAI en el navegador. Completa el inicio de sesión y pulsa «Actualizar ahora» en la barra.');
        });
        const loginRow = new Adw.ActionRow({
            title: 'Iniciar sesión en OpenAI (ChatGPT)…',
        });
        loginRow.add_suffix(loginButton);
        loginGroup.add(loginRow);

        const openButton = new Gtk.Button({label: 'Abrir opencode.ai/go'});
        openButton.valign = Gtk.Align.CENTER;
        openButton.connect('clicked', () => {
            try {
                Gio.AppInfo.launch_default_for_uri('https://opencode.ai/go', null);
            } catch (e) {
                setStatus(`No pude abrir opencode.ai/go: ${e.message}`);
                return;
            }
            setStatus('Se abrió opencode.ai/go en el navegador. Copia la clave y pégala en el campo de arriba.');
        });
        const openRow = new Adw.ActionRow({title: 'Clave de OpenCode Go'});
        openRow.add_suffix(openButton);
        loginGroup.add(openRow);

        const saveGroup = new Adw.PreferencesGroup({title: 'Guardar'});
        const saveBox = new Gtk.Box({
            orientation: Gtk.Orientation.VERTICAL,
            spacing: 12,
        });
        saveBox.set_margin_top(12);
        saveBox.set_margin_bottom(12);
        saveBox.set_margin_start(12);
        saveBox.set_margin_end(12);

        const buttonsBox = new Gtk.Box({
            orientation: Gtk.Orientation.HORIZONTAL,
            spacing: 12,
        });

        const saveButton = new Gtk.Button({label: 'Guardar'});
        saveButton.add_css_class('suggested-action');
        saveButton.connect('clicked', () => {
            const data = readCredentials();
            const fields = [
                ['opencodeGoKey', opencodeEntry],
                ['openaiAccessToken', openaiEntry],
                ['openaiAccountId', accountEntry],
            ];
            for (const [key, entry] of fields) {
                const value = entry.get_text().trim();
                if (value)
                    data[key] = value;
                else
                    delete data[key];
            }
            try {
                writeCredentials(data);
                setStatus('Guardado. Cierra esta ventana y pulsa «Actualizar ahora» en el menú de la barra.');
            } catch (e) {
                setStatus(`No pude guardar las credenciales: ${e.message}`);
            }
        });

        const clearButton = new Gtk.Button({label: 'Borrar credenciales manuales'});
        clearButton.connect('clicked', () => {
            opencodeEntry.set_text('');
            openaiEntry.set_text('');
            accountEntry.set_text('');
            const data = readCredentials();
            delete data.opencodeGoKey;
            delete data.openaiAccessToken;
            delete data.openaiAccountId;
            try {
                writeCredentials(data);
                setStatus('Credenciales manuales borradas; se usarán las de opencode/Codex.');
            } catch (e) {
                setStatus(`No pude borrar las credenciales manuales: ${e.message}`);
            }
        });

        buttonsBox.append(saveButton);
        buttonsBox.append(clearButton);
        saveBox.append(buttonsBox);
        saveBox.append(statusLabel);

        const saveRow = new Adw.PreferencesRow();
        saveRow.set_activatable(false);
        saveRow.set_child(saveBox);
        saveGroup.add(saveRow);

        page.add(credentialsGroup);
        page.add(loginGroup);
        page.add(saveGroup);
        window.add(page);
    }
}
