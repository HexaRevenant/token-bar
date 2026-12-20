//! Tests del formato de la cuota para la barra y el menú, fuera del shell.
//!
//! Se ejecutan con:  gjs -m test/format.test.js

import System from 'system';

import * as format from '../extension/lib/format.js';

let failures = 0;
let total = 0;

function check(name, condition, detail = '') {
    total++;
    if (condition)
        return;
    failures++;
    printerr(`FAIL ${name}${detail ? `: ${detail}` : ''}`);
}

function equal(name, actual, expected) {
    check(name, actual === expected, `esperaba «${expected}», obtuve «${actual}»`);
}

function jsonEqual(name, actual, expected) {
    const rendered = JSON.stringify(actual);
    const wanted = JSON.stringify(expected);
    check(name, rendered === wanted, `esperaba ${wanted}, obtuve ${rendered}`);
}

function pairs(section) {
    return section.rows.map(row => [row.label, row.value]);
}

// Fechas construidas en hora local: el resultado no depende de la zona horaria.
const RESET_ROLLING = new Date(2026, 11, 18, 12, 45).toISOString();
const RESET_WEEKLY = new Date(2026, 11, 21, 0, 0).toISOString();
const RESET_OPENAI = Math.floor(new Date(2026, 11, 19, 8, 30).getTime() / 1000);

// --- Porcentajes -------------------------------------------------------------

equal('porcentaje entero', format.formatPercent(75), '75%');
equal('cero es «0%»', format.formatPercent(0), '0%');
equal('cien es «100%»', format.formatPercent(100), '100%');
equal('redondea decimales', format.formatPercent(61.5), '62%');
equal('null no se formatea', format.formatPercent(null), null);
equal('NaN no se formatea', format.formatPercent(Number.NaN), null);
equal('una cadena no se formatea', format.formatPercent('50'), null);

// --- Niveles -----------------------------------------------------------------

equal('30% restante es nivel normal', format.quotaLevel(30), 'ok');
equal('29% restante es aviso', format.quotaLevel(29), 'warn');
equal('10% restante es aviso', format.quotaLevel(10), 'warn');
equal('9% restante es peligro', format.quotaLevel(9), 'danger');
equal('0% restante es peligro', format.quotaLevel(0), 'danger');
equal('50% restante es nivel normal', format.quotaLevel(50), 'ok');
equal('sin dato no hay nivel', format.quotaLevel(null), null);
equal('NaN no tiene nivel', format.quotaLevel(Number.NaN), null);

// --- Datos de ejemplo --------------------------------------------------------

const STATS = {
    generatedAt: new Date(2026, 11, 18, 9, 5, 7).getTime(),
    opencode: {
        available: true,
        error: null,
        windows: {
            rolling: {remainingPercent: 75, usedPercent: 25, status: 'ok',
                resetsAt: RESET_ROLLING},
            weekly: {remainingPercent: 40, usedPercent: 60, status: 'rate-limited',
                resetsAt: RESET_WEEKLY},
            monthly: {remainingPercent: 90, usedPercent: 10, status: 'ok',
                resetsAt: null},
        },
    },
    openai: {
        available: true,
        error: null,
        windows: {
            primary: {usedPercent: 4, remainingPercent: 96, windowSeconds: 604800,
                resetAt: RESET_OPENAI},
            secondary: null,
        },
        credits: {balance: 12, unlimited: false, available: 3, applicable: 2},
        limitReached: false,
    },
};

// --- Barra con ventanas ------------------------------------------------------

function withValues(list) {
    return list.map(group => [
        group.label,
        group.windows.map(window => [window.tag, window.value, window.level]),
    ]);
}

const groups = format.formatGroups(STATS);
jsonEqual('la barra muestra cada ventana con su % restante y su nivel',
    withValues(groups),
    [['OpenCode', [['H', '75%', 'ok'], ['S', '40%', 'ok'], ['M', '90%', 'ok']]],
        ['OpenAI', [['S', '96%', 'ok']]]]);
check('cada grupo trae un icono', groups.every(group =>
    typeof group.icon === 'string' && group.icon !== ''));
check('los iconos son distintos', groups[0].icon !== groups[1].icon);

const secondWindow = format.formatGroups({
    ...STATS,
    openai: {...STATS.openai, windows: {
        primary: {remainingPercent: 55, windowSeconds: 604800},
        secondary: {remainingPercent: 9, windowSeconds: 18000},
    }},
});
jsonEqual('OpenAI muestra todas sus ventanas presentes',
    withValues(secondWindow)[1],
    ['OpenAI', [['S', '55%', 'ok'], ['H', '9%', 'danger']]]);

const partial = format.formatGroups({
    ...STATS,
    openai: {available: false, error: 'no existe', windows: null},
});
jsonEqual('un proveedor caído queda en «—» sin ocultar el otro',
    withValues(partial),
    [['OpenCode', [['H', '75%', 'ok'], ['S', '40%', 'ok'], ['M', '90%', 'ok']]],
        ['OpenAI', [[null, '—', null]]]]);

const none = format.formatGroups(null);
jsonEqual('sin lectura todavía hay dos columnas en «—»',
    withValues(none),
    [['OpenCode', [[null, '—', null]]], ['OpenAI', [[null, '—', null]]]]);

jsonEqual('las ventanas sin porcentaje no se dibujan',
    withValues(format.formatGroups({opencode: {available: true, windows: {
        rolling: {remainingPercent: null}, weekly: {remainingPercent: 55}, monthly: null,
    }}}))[0],
    ['OpenCode', [['S', '55%', 'ok']]]);

// --- Nombres de ventana ------------------------------------------------------

equal('OpenCode: rolling', format.windowLabel('opencode', 'rolling', {}), 'Últimas 5 horas');
equal('OpenCode: weekly', format.windowLabel('opencode', 'weekly', {}), 'Semanal');
equal('OpenCode: monthly', format.windowLabel('opencode', 'monthly', {}), 'Mensual');
equal('OpenCode: nombre desconocido', format.windowLabel('opencode', 'otra', {}), 'otra');
equal('OpenAI: 5 horas', format.windowLabel('openai', 'primary', {windowSeconds: 18000}), 'Sesión (5 h)');
equal('OpenAI: semanal', format.windowLabel('openai', 'primary', {windowSeconds: 604800}), 'Semanal');
equal('OpenAI: diaria', format.windowLabel('openai', 'primary', {windowSeconds: 86400}), 'Diaria');
equal('OpenAI: mensual', format.windowLabel('openai', 'primary', {windowSeconds: 2592000}), 'Mensual');
equal('OpenAI: dos horas', format.windowLabel('openai', 'secondary', {windowSeconds: 7200}), '2 h');
equal('OpenAI: minutos', format.windowLabel('openai', 'secondary', {windowSeconds: 5400}), '90 min');
equal('OpenAI: dos días', format.windowLabel('openai', 'secondary', {windowSeconds: 172800}), '2 días');
equal('OpenAI: sin duración, principal', format.windowLabel('openai', 'primary', {}), 'Principal');
equal('OpenAI: sin duración, secundaria', format.windowLabel('openai', 'secondary', {}), 'Secundaria');

// --- Etiquetas cortas de la barra -------------------------------------------

equal('etiqueta OpenCode: H', format.windowTag('opencode', 'rolling', {}), 'H');
equal('etiqueta OpenCode: S', format.windowTag('opencode', 'weekly', {}), 'S');
equal('etiqueta OpenCode: M', format.windowTag('opencode', 'monthly', {}), 'M');
equal('etiqueta OpenAI: 5 h', format.windowTag('openai', 'primary', {windowSeconds: 18000}), 'H');
equal('etiqueta OpenAI: semanal', format.windowTag('openai', 'primary', {windowSeconds: 604800}), 'S');
equal('etiqueta OpenAI: diaria', format.windowTag('openai', 'primary', {windowSeconds: 86400}), 'D');
equal('etiqueta OpenAI: mensual', format.windowTag('openai', 'primary', {windowSeconds: 2592000}), 'M');
equal('etiqueta OpenAI: dos horas', format.windowTag('openai', 'secondary', {windowSeconds: 7200}), '2H');
equal('etiqueta OpenAI: minutos', format.windowTag('openai', 'secondary', {windowSeconds: 5400}), '90m');
equal('etiqueta OpenAI: sin duración', format.windowTag('openai', 'primary', {}), 'P');

// --- Horas -------------------------------------------------------------------

const clock = new Date(2026, 11, 18, 9, 5, 7);
equal('la hora se muestra local con dos dígitos', format.formatTime(clock.getTime()), '09:05:07');
equal('una hora inválida no se muestra', format.formatTime(Number.NaN), null);
equal('el reinicio se muestra local',
    format.formatResetTime(new Date(2026, 11, 18, 12, 45).getTime()), '18 dic 12:45');
equal('el reinicio rellena hora y minutos',
    format.formatResetTime(new Date(2026, 0, 5, 8, 3).getTime()), '5 ene 08:03');
equal('un reinicio inválido no se muestra', format.formatResetTime(null), null);

// --- Secciones del menú ------------------------------------------------------

const sections = format.menuSections(STATS);
equal('el menú tiene una sección por proveedor', sections.length, 2);
equal('la primera sección es OpenCode Go', sections[0].title, 'OpenCode Go');
equal('la segunda sección es OpenAI · Codex', sections[1].title, 'OpenAI · Codex');
equal('OpenCode Go no tiene error', sections[0].error, null);
jsonEqual('filas de OpenCode Go', pairs(sections[0]), [
    ['Últimas 5 horas', '75% restante'],
    ['Se restablece', '18 dic 12:45'],
    ['Semanal', '40% restante'],
    ['Estado', 'rate-limited'],
    ['Se restablece', '21 dic 00:00'],
    ['Mensual', '90% restante'],
]);
jsonEqual('filas de OpenAI · Codex', pairs(sections[1]), [
    ['Semanal', '96% restante'],
    ['Se restablece', '19 dic 08:30'],
    ['Créditos', '12'],
    ['Reinicios de cuota', '2 aplicables / 3 disponibles'],
]);
check('las filas de detalle se marcan como detalle',
    sections[0].rows.filter(row => row.kind === 'detail').length === 3,
    JSON.stringify(sections[0].rows));

const reached = format.menuSections({
    ...STATS,
    openai: {...STATS.openai, limitReached: true,
        credits: {unlimited: true, balance: null, available: null, applicable: null}},
});
jsonEqual('límite alcanzado y créditos ilimitados', pairs(reached[1]), [
    ['Semanal', '96% restante'],
    ['Se restablece', '19 dic 08:30'],
    ['Estado', 'límite alcanzado'],
    ['Créditos', 'ilimitados'],
]);

const empty = format.menuSections({
    ...STATS,
    opencode: {available: true, error: null, windows: {rolling: null, weekly: null, monthly: null}},
});
equal('un proveedor disponible sin ventanas explica que no hay datos', empty[0].error, 'sin datos de cuota');
jsonEqual('un proveedor sin ventanas no tiene filas', empty[0].rows, []);

const broken = format.menuSections({
    ...STATS,
    opencode: {available: false, error: 'no encontré la credencial de OpenCode Go', windows: null},
});
equal('un proveedor caído expone el error en el menú', broken[0].error,
    'no encontré la credencial de OpenCode Go');
jsonEqual('un proveedor caído no tiene filas', broken[0].rows, []);
equal('un proveedor ausente queda en «sin datos»', sections.length === 2
    ? format.menuSections({})[1].error : '', 'sin datos');

printerr(`${total - failures}/${total} comprobaciones OK`);
System.exit(failures === 0 ? 0 : 1);
