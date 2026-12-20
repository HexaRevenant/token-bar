/** Formato de la cuota para la barra y el menú. Sin IO: todo entra como el
 *  JSON del ayudante y sale como texto o como filas. Se prueba con `gjs -m`,
 *  fuera del shell.
 *
 *  La barra muestra cada ventana con su porcentaje RESTANTE (OpenCode Go: 5 h,
 *  semanal y mensual; OpenAI: las ventanas que publique la API); el menú las
 *  lista con su reinicio.
 *
 *  Iconos: nombres de archivo en extension/icons/<nombre>.png (logos oficiales
 *  de OpenCode y OpenAI en blanco, para la barra oscura).
 */

export const ICONS = {
    opencode: 'opencode',
    openai: 'openai',
};

/** Separador entre grupos de la barra. La extensión dibuja uno tenue por su
 *  cuenta; en texto plano queda este carácter. */
export const SEPARATOR = '\u2502';

/** Los dos proveedores, en el orden en que aparecen en la barra y en el menú. */
export const SOURCES = [
    {key: 'opencode', label: 'OpenCode', title: 'OpenCode Go', icon: ICONS.opencode},
    {key: 'openai', label: 'OpenAI', title: 'OpenAI · Codex', icon: ICONS.openai},
];

const OPENCODE_LABELS = {
    rolling: 'Últimas 5 horas',
    weekly: 'Semanal',
    monthly: 'Mensual',
};

const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun',
    'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

function finite(value) {
    return typeof value === 'number' && Number.isFinite(value);
}

/** Porcentaje entero: 75 -> «75%». Null si no es un número válido. */
export function formatPercent(value) {
    if (!finite(value))
        return null;
    return `${Math.round(value)}%`;
}

/** Nivel de aviso según el porcentaje restante: normal ≥30%, aviso <30%,
 *  peligro <10%. */
export function quotaLevel(remaining) {
    if (!finite(remaining))
        return null;
    if (remaining >= 30)
        return 'ok';
    if (remaining >= 10)
        return 'warn';
    return 'danger';
}

const OPENCODE_TAGS = {rolling: 'H', weekly: 'S', monthly: 'M'};
const OPENAI_TAGS = {18000: 'H', 86400: 'D', 604800: 'S', 2592000: 'M'};

function shortDuration(seconds) {
    if (!finite(seconds) || seconds <= 0)
        return null;
    if (OPENAI_TAGS[seconds])
        return OPENAI_TAGS[seconds];
    if (seconds % 86400 === 0)
        return `${seconds / 86400}D`;
    if (seconds % 3600 === 0)
        return `${seconds / 3600}H`;
    return `${Math.round(seconds / 60)}m`;
}

/** Etiqueta corta de una ventana para la barra: H (5 h), S (semanal), M (mensual)... */
export function windowTag(key, windowKey, window) {
    if (key === 'opencode')
        return OPENCODE_TAGS[windowKey] ?? windowKey;
    return shortDuration(window?.windowSeconds) ?? (windowKey === 'primary' ? 'P' : 'S');
}

function windowEntries(sourceKey, data) {
    const order = sourceKey === 'opencode'
        ? ['rolling', 'weekly', 'monthly']
        : ['primary', 'secondary'];
    const entries = [];
    for (const name of order) {
        const window = data.windows?.[name];
        if (window)
            entries.push([name, window]);
    }
    return entries;
}

/** Los grupos de la barra: un grupo por proveedor, siempre los dos, cada uno
 *  con sus ventanas visibles ({tag, value, level}). Una fuente sin datos queda
 *  en un solo «—». */
export function formatGroups(stats) {
    return SOURCES.map(source => {
        const data = stats?.[source.key];
        const windows = [];
        if (data?.available) {
            for (const [name, window] of windowEntries(source.key, data)) {
                const value = formatPercent(window.remainingPercent);
                if (value === null)
                    continue;
                windows.push({
                    tag: windowTag(source.key, name, window),
                    value,
                    level: quotaLevel(window.remainingPercent),
                });
            }
        }
        if (windows.length === 0)
            windows.push({tag: null, value: '—', level: null});
        return {icon: source.icon, label: source.label, windows};
    });
}

function durationLabel(seconds) {
    if (!finite(seconds) || seconds <= 0)
        return null;
    if (seconds === 18000)
        return 'Sesión (5 h)';
    if (seconds === 86400)
        return 'Diaria';
    if (seconds === 604800)
        return 'Semanal';
    if (seconds === 2592000)
        return 'Mensual';
    if (seconds % 86400 === 0)
        return `${seconds / 86400} días`;
    if (seconds % 3600 === 0)
        return `${seconds / 3600} h`;
    return `${Math.round(seconds / 60)} min`;
}

/** Nombre legible de una ventana de cuota. */
export function windowLabel(key, windowKey, window) {
    if (key === 'opencode')
        return OPENCODE_LABELS[windowKey] ?? windowKey;
    return durationLabel(window?.windowSeconds) ?? (windowKey === 'primary' ? 'Principal' : 'Secundaria');
}

/** Hora local de reinicio: «18 dic 12:45». */
export function formatResetTime(epochMs) {
    if (!finite(epochMs))
        return null;
    const date = new Date(epochMs);
    if (Number.isNaN(date.getTime()))
        return null;
    const pad = number => String(number).padStart(2, '0');
    return `${date.getDate()} ${MONTHS[date.getMonth()]} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** Hora local hh:mm:ss. */
export function formatTime(ms) {
    if (!finite(ms))
        return null;
    const date = new Date(ms);
    const pad = number => String(number).padStart(2, '0');
    return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function opencodeWindows(data) {
    const windows = [];
    for (const key of ['rolling', 'weekly', 'monthly']) {
        const window = data.windows?.[key];
        if (!window || !finite(window.remainingPercent))
            continue;
        windows.push({
            key,
            label: windowLabel('opencode', key, window),
            percent: formatPercent(window.remainingPercent),
            remaining: window.remainingPercent,
            level: quotaLevel(window.remainingPercent),
            resets: window.resetsAt
                ? formatResetTime(Date.parse(window.resetsAt))
                : null,
            status: window.status && window.status !== 'ok' ? window.status : null,
        });
    }
    return windows;
}

function openaiWindows(data) {
    const windows = [];
    for (const key of ['primary', 'secondary']) {
        const window = data.windows?.[key];
        if (!window || !finite(window.remainingPercent))
            continue;
        windows.push({
            key,
            label: windowLabel('openai', key, window),
            percent: formatPercent(window.remainingPercent),
            remaining: window.remainingPercent,
            level: quotaLevel(window.remainingPercent),
            resets: finite(window.resetAt)
                ? formatResetTime(window.resetAt * 1000)
                : null,
            status: null,
        });
    }
    return windows;
}

function openaiExtras(data) {
    const extras = [];
    if (data.limitReached === true) {
        extras.push({label: 'Estado', value: 'límite alcanzado', kind: 'detail'});
    }

    const credits = data.credits;
    if (credits) {
        if (credits.unlimited === true) {
            extras.push({label: 'Créditos', value: 'ilimitados', kind: 'main'});
        } else if (finite(credits.balance)) {
            extras.push({label: 'Créditos', value: String(credits.balance), kind: 'main'});
        }

        if (finite(credits.available)) {
            extras.push({
                label: 'Reinicios de cuota',
                value: `${credits.applicable ?? '—'} aplicables / ${credits.available} disponibles`,
                kind: 'detail',
            });
        }
    }
    return extras;
}

/** El menú como datos: una sección por proveedor con su icono, sus ventanas
 *  (`remaining` para la barra de progreso) y sus extras `{label, value, kind}`.
 *  Una fuente caída trae `error` y ninguna ventana ni extra. */
export function menuSections(stats) {
    return SOURCES.map(source => {
        const data = stats?.[source.key];
        const section = {
            key: source.key,
            title: source.title,
            icon: source.icon,
            error: null,
            windows: [],
            extras: [],
        };

        if (!data?.available) {
            section.error = data?.error || 'sin datos';
            return section;
        }

        if (source.key === 'opencode') {
            section.windows = opencodeWindows(data);
        } else {
            section.windows = openaiWindows(data);
            section.extras = openaiExtras(data);
        }

        if (section.windows.length === 0 && section.extras.length === 0)
            section.error = 'sin datos de cuota';
        return section;
    });
}
