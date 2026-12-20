/** Formato de la cuota para la barra y el menú. Sin IO: todo entra como el
 *  JSON del ayudante y sale como texto o como filas. Se prueba con `gjs -m`,
 *  fuera del shell.
 *
 *  La barra muestra el porcentaje RESTANTE de la ventana más ajustada de cada
 *  proveedor; el menú lista todas las ventanas con su reinicio.
 *
 *  Iconos: Nerd Fonts, cubiertos por «Symbols Nerd Font». Se verificaron contra
 *  la cobertura de la fuente instalada.
 */

export const ICONS = {
    opencode: '\uf121', // nf-fa-code
    openai: '\uf0e7',   // nf-fa-bolt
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

/** Nivel de aviso según el porcentaje restante. */
export function quotaLevel(remaining) {
    if (!finite(remaining))
        return null;
    if (remaining >= 50)
        return 'ok';
    if (remaining >= 20)
        return 'warn';
    return 'danger';
}

/** El menor porcentaje restante entre las ventanas del proveedor. */
export function tightestRemaining(source) {
    const windows = source?.windows;
    if (!windows || typeof windows !== 'object')
        return null;

    let tightest = null;
    for (const window of Object.values(windows)) {
        const remaining = window?.remainingPercent;
        if (!finite(remaining))
            continue;
        tightest = tightest === null ? remaining : Math.min(tightest, remaining);
    }
    return tightest;
}

/** Los grupos de la barra: un grupo por proveedor, siempre los dos, para que
 *  el ancho no cambie. Una fuente sin datos queda en «—». */
export function formatGroups(stats) {
    return SOURCES.map(source => {
        const data = stats?.[source.key];
        const remaining = data?.available ? tightestRemaining(data) : null;
        return {
            icon: source.icon,
            label: source.label,
            value: formatPercent(remaining) ?? '—',
            level: quotaLevel(remaining),
        };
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

function opencodeRows(data) {
    const rows = [];
    for (const name of ['rolling', 'weekly', 'monthly']) {
        const window = data.windows?.[name];
        if (!window)
            continue;
        const percent = formatPercent(window.remainingPercent);
        if (percent !== null)
            rows.push({label: windowLabel('opencode', name, window), value: `${percent} restante`, kind: 'main'});
        if (window.status && window.status !== 'ok')
            rows.push({label: 'Estado', value: window.status, kind: 'detail'});
        if (window.resetsAt) {
            const reset = formatResetTime(Date.parse(window.resetsAt));
            if (reset)
                rows.push({label: 'Se restablece', value: reset, kind: 'detail'});
        }
    }
    return rows;
}

function openaiRows(data) {
    const rows = [];
    for (const name of ['primary', 'secondary']) {
        const window = data.windows?.[name];
        if (!window)
            continue;
        const percent = formatPercent(window.remainingPercent);
        if (percent !== null) {
            rows.push({label: windowLabel('openai', name, window),
                value: `${percent} restante`, kind: 'main'});
        }
        if (finite(window.resetAt)) {
            const reset = formatResetTime(window.resetAt * 1000);
            if (reset)
                rows.push({label: 'Se restablece', value: reset, kind: 'detail'});
        }
    }

    if (data.limitReached === true)
        rows.push({label: 'Estado', value: 'límite alcanzado', kind: 'detail'});

    const credits = data.credits;
    if (credits) {
        if (credits.unlimited === true)
            rows.push({label: 'Créditos', value: 'ilimitados', kind: 'main'});
        else if (finite(credits.balance))
            rows.push({label: 'Créditos', value: String(credits.balance), kind: 'main'});

        if (finite(credits.available)) {
            rows.push({label: 'Reinicios de cuota',
                value: `${credits.applicable ?? '—'} aplicables / ${credits.available} disponibles`,
                kind: 'detail'});
        }
    }
    return rows;
}

/** El menú como datos: una sección por proveedor con sus filas `{label, value,
 *  kind}` (`main` o `detail`). Una fuente caída trae `error` y ninguna fila. */
export function menuSections(stats) {
    return SOURCES.map(source => {
        const data = stats?.[source.key];
        const section = {key: source.key, title: source.title, error: null, rows: []};

        if (!data?.available) {
            section.error = data?.error || 'sin datos';
            return section;
        }

        const rows = source.key === 'opencode' ? opencodeRows(data) : openaiRows(data);
        if (rows.length === 0)
            section.error = 'sin datos de cuota';
        else
            section.rows = rows;
        return section;
    });
}
