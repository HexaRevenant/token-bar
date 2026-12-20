/** Formato de los tokens para la barra y el menú. Sin IO: todo entra como el
 *  JSON del ayudante y sale como texto o como filas. Se prueba con `gjs -m`,
 *  fuera del shell.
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

/** Las dos fuentes, en el orden en que aparecen en la barra y en el menú. */
export const SOURCES = [
    {key: 'opencode', label: 'OpenCode', icon: ICONS.opencode},
    {key: 'openai', label: 'OpenAI', icon: ICONS.openai},
];

const UNITS = ['', 'K', 'M', 'B'];

/** Número de tokens en forma compacta: 999, 1K, 12.3K, 184K, 1.2M. */
export function formatTokens(value) {
    if (typeof value !== 'number' || !Number.isFinite(value) || value < 0)
        return null;

    let index = 0;
    let scaled = value;
    while (index < UNITS.length - 1 && Math.round(scaled) >= 1000) {
        scaled /= 1000;
        index++;
    }

    if (index === 0)
        return String(Math.round(value));

    const text = scaled < 100 ? scaled.toFixed(1).replace(/\.0$/, '') : String(Math.round(scaled));
    return `${text}${UNITS[index]}`;
}

/** Coste en dólares, o null si no hay nada que mostrar. */
export function formatCost(value) {
    if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0)
        return null;
    if (value < 0.01)
        return 'US$ <0.01';
    return `US$ ${value.toFixed(2)}`;
}

/** Hora local hh:mm:ss. */
export function formatTime(ms) {
    if (typeof ms !== 'number' || !Number.isFinite(ms))
        return null;
    const date = new Date(ms);
    const pad = number => String(number).padStart(2, '0');
    return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/** Los grupos de la barra: un grupo por fuente, siempre los dos, para que el
 *  ancho no cambie. Una fuente sin datos queda en «—». */
export function formatGroups(stats) {
    return SOURCES.map(source => {
        const data = stats?.[source.key];
        const value = data?.available ? formatTokens(data.today?.total) : null;
        return {icon: source.icon, label: source.label, value: value ?? '—'};
    });
}

/** Filas del desglose de tokens de hoy.
 *
 *  En OpenCode la caché y el razonamiento se suman aparte: el total es
 *  entrada + salida + razonamiento + caché. En OpenAI (Codex) la caché ya está
 *  dentro de la entrada y el razonamiento dentro de la salida, así que solo se
 *  nombran como parte de ellas. */
export function breakdownRows(key, tokens) {
    if (!tokens || typeof tokens !== 'object')
        return [];

    const rows = [];
    const add = (label, value) => {
        const text = formatTokens(value);
        if (text !== null)
            rows.push({label, value: text});
    };

    add('Entrada', tokens.input);
    add('Salida', tokens.output);

    if (key === 'openai') {
        add('Razonamiento (de salida)', tokens.reasoning);
        const cacheRead = Number.isFinite(tokens.cacheRead) ? tokens.cacheRead : null;
        const cacheWrite = Number.isFinite(tokens.cacheWrite) ? tokens.cacheWrite : null;
        if (cacheRead !== null || cacheWrite !== null)
            add('Caché (de entrada)', (cacheRead ?? 0) + (cacheWrite ?? 0));
    } else {
        add('Razonamiento', tokens.reasoning);
        const cacheRead = Number.isFinite(tokens.cacheRead) ? tokens.cacheRead : null;
        const cacheWrite = Number.isFinite(tokens.cacheWrite) ? tokens.cacheWrite : null;
        if (cacheRead !== null || cacheWrite !== null)
            add('Caché', (cacheRead ?? 0) + (cacheWrite ?? 0));
    }

    return rows;
}

function sessionsText(sessions) {
    if (!sessions)
        return null;
    const today = Number.isFinite(sessions.today) ? sessions.today : null;
    const total = Number.isFinite(sessions.total) ? sessions.total : null;
    if (today !== null && total !== null)
        return `${today} hoy · ${total} en total`;
    if (today !== null)
        return `${today} hoy`;
    if (total !== null)
        return `${total} en total`;
    return null;
}

/** El menú como datos: una sección por fuente con sus filas `{label, value,
 *  kind}` (`main` o `detail`). Una fuente caída trae `error` y ninguna fila. */
export function menuSections(stats) {
    return SOURCES.map(source => {
        const data = stats?.[source.key];
        const section = {key: source.key, title: source.label, error: null, rows: []};

        if (!data?.available) {
            section.error = data?.error || 'sin datos';
            return section;
        }

        const today = formatTokens(data.today?.total);
        if (data.today && today !== null)
            section.rows.push({label: 'Hoy', value: today, kind: 'main'});

        const total = formatTokens(data.total?.total);
        if (data.total && total !== null)
            section.rows.push({label: 'Total', value: total, kind: 'main'});

        for (const row of breakdownRows(source.key, data.today))
            section.rows.push({...row, kind: 'detail'});

        const sessions = sessionsText(data.sessions);
        if (sessions)
            section.rows.push({label: 'Sesiones', value: sessions, kind: 'main'});

        const cost = formatCost(data.today?.cost);
        if (cost)
            section.rows.push({label: 'Coste de hoy', value: cost, kind: 'main'});

        return section;
    });
}
