//! Tests del formato de la barra y del menú, fuera del shell.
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

// --- Números compactos -----------------------------------------------------

equal('cero es «0»', format.formatTokens(0), '0');
equal('menos de mil va entero', format.formatTokens(999), '999');
equal('mil es «1K»', format.formatTokens(1000), '1K');
equal('1234 es «1.2K»', format.formatTokens(1234), '1.2K');
equal('12345 es «12.3K»', format.formatTokens(12345), '12.3K');
equal('123456 es «123K»', format.formatTokens(123456), '123K');
equal('183795 es «184K»', format.formatTokens(183795), '184K');
equal('99950 redondea a «100K»', format.formatTokens(99950), '100K');
equal('999500 promueve a «1M»', format.formatTokens(999500), '1M');
equal('un millón es «1M»', format.formatTokens(1000000), '1M');
equal('1234567 es «1.2M»', format.formatTokens(1234567), '1.2M');
equal('1500000000 es «1.5B»', format.formatTokens(1500000000), '1.5B');
equal('null no se formatea', format.formatTokens(null), null);
equal('negativo no se formatea', format.formatTokens(-1), null);
equal('NaN no se formatea', format.formatTokens(Number.NaN), null);
equal('una cadena no se formatea', format.formatTokens('123'), null);

// --- Coste -------------------------------------------------------------------

equal('coste cero no se muestra', format.formatCost(0), null);
equal('coste mínimo es «US$ <0.01»', format.formatCost(0.004), 'US$ <0.01');
equal('coste con dos decimales', format.formatCost(0.5), 'US$ 0.50');
equal('coste entero con dos decimales', format.formatCost(12), 'US$ 12.00');
equal('coste inválido no se muestra', format.formatCost(Number.NaN), null);

// --- Grupos de la barra ------------------------------------------------------

const STATS = {
    generatedAt: new Date(2026, 11, 18, 9, 5, 7).getTime(),
    opencode: {
        available: true,
        error: null,
        today: {total: 63405, input: 12345, output: 5445, reasoning: 33455,
            cacheRead: 12000, cacheWrite: 160, cost: 0.5},
        total: {total: 70000, input: 20000, output: 6000, reasoning: 34000,
            cacheRead: 9900, cacheWrite: 100, cost: 1.75},
        sessions: {today: 2, total: 21},
    },
    openai: {
        available: true,
        error: null,
        today: {total: 183795, input: 183657, output: 138, reasoning: 0,
            cacheRead: 152960, cacheWrite: 0},
        total: {total: 183795},
        sessions: {today: 1, total: 1},
    },
};

const groups = format.formatGroups(STATS);
jsonEqual('la barra muestra OpenCode y OpenAI con los tokens de hoy',
    groups.map(group => [group.label, group.value]),
    [['OpenCode', '63.4K'], ['OpenAI', '184K']]);
check('cada grupo trae un icono', groups.every(group =>
    typeof group.icon === 'string' && group.icon !== ''));
check('los iconos son distintos', groups[0].icon !== groups[1].icon);

const partial = format.formatGroups({
    ...STATS,
    openai: {available: false, error: 'no existe', today: null, total: null},
});
jsonEqual('una fuente caída queda en «—» sin ocultar la otra',
    partial.map(group => [group.label, group.value]),
    [['OpenCode', '63.4K'], ['OpenAI', '—']]);

const none = format.formatGroups(null);
jsonEqual('sin lectura todavía hay dos columnas en «—»',
    none.map(group => [group.label, group.value]),
    [['OpenCode', '—'], ['OpenAI', '—']]);

// --- Desglose de hoy ---------------------------------------------------------

jsonEqual('desglose de OpenCode: la caché y el razonamiento suman al total',
    format.breakdownRows('opencode', STATS.opencode.today),
    [{label: 'Entrada', value: '12.3K'},
        {label: 'Salida', value: '5.4K'},
        {label: 'Razonamiento', value: '33.5K'},
        {label: 'Caché', value: '12.2K'}]);

jsonEqual('desglose de OpenAI: caché y razonamiento van dentro de entrada y salida',
    format.breakdownRows('openai', STATS.openai.today),
    [{label: 'Entrada', value: '184K'},
        {label: 'Salida', value: '138'},
        {label: 'Razonamiento (de salida)', value: '0'},
        {label: 'Caché (de entrada)', value: '153K'}]);

jsonEqual('un total sin desglose no inventa filas',
    format.breakdownRows('openai', {total: 10}), []);
jsonEqual('sin tokens no hay desglose', format.breakdownRows('opencode', null), []);

// --- Secciones del menú ------------------------------------------------------

const sections = format.menuSections(STATS);
equal('el menú tiene una sección por herramienta', sections.length, 2);
equal('la primera sección es OpenCode', sections[0].title, 'OpenCode');
equal('la segunda sección es OpenAI', sections[1].title, 'OpenAI');
jsonEqual('filas de OpenCode', pairs(sections[0]), [
    ['Hoy', '63.4K'],
    ['Total', '70K'],
    ['Entrada', '12.3K'],
    ['Salida', '5.4K'],
    ['Razonamiento', '33.5K'],
    ['Caché', '12.2K'],
    ['Sesiones', '2 hoy · 21 en total'],
    ['Coste de hoy', 'US$ 0.50'],
]);
jsonEqual('filas de OpenAI', pairs(sections[1]), [
    ['Hoy', '184K'],
    ['Total', '184K'],
    ['Entrada', '184K'],
    ['Salida', '138'],
    ['Razonamiento (de salida)', '0'],
    ['Caché (de entrada)', '153K'],
    ['Sesiones', '1 hoy · 1 en total'],
]);
check('las filas de desglose se marcan como detalle',
    sections[0].rows.filter(row => row.kind === 'detail').length === 4,
    JSON.stringify(sections[0].rows));

const freeStats = {
    ...STATS,
    opencode: {...STATS.opencode, today: {...STATS.opencode.today, cost: 0}},
    openai: {...STATS.openai, total: null, sessions: {today: 1, total: null}},
};
const freeSections = format.menuSections(freeStats);
check('coste cero no agrega fila', !freeSections[0].rows.some(row => row.label === 'Coste de hoy'));
jsonEqual('sin total de sesiones queda solo «1 hoy»',
    freeSections[1].rows.find(row => row.label === 'Sesiones'),
    {label: 'Sesiones', value: '1 hoy', kind: 'main'});
check('sin total de tokens no hay fila Total',
    !freeSections[1].rows.some(row => row.label === 'Total'));

const broken = format.menuSections({
    ...STATS,
    opencode: {available: false, error: 'no encontré opencode.db', today: null, total: null},
});
equal('una fuente rota expone el error en el menú', broken[0].error, 'no encontré opencode.db');
jsonEqual('una fuente rota no tiene filas', broken[0].rows, []);

// --- Hora --------------------------------------------------------------------

const clock = new Date(2026, 11, 18, 9, 5, 7);
equal('la hora se muestra local con dos dígitos', format.formatTime(clock.getTime()), '09:05:07');
equal('una hora inválida no se muestra', format.formatTime(Number.NaN), null);

printerr(`${total - failures}/${total} comprobaciones OK`);
System.exit(failures === 0 ? 0 : 1);
