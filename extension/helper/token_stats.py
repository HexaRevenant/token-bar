#!/usr/bin/env python3
"""Lectura de tokens consumidos por OpenCode y por OpenAI (Codex).

Solo lee: abre las bases SQLite en modo solo lectura y recorre los rollouts de
Codex que cambiaron desde la medianoche local. Imprime un JSON por stdout:

    {
      "generatedAt": <ms>,
      "opencode": { "available", "error", "today", "total", "sessions" },
      "openai":   { "available", "error", "today", "total", "sessions" }
    }

Cada bloque de tokens trae `total` y, cuando la fuente lo permite, el desglose
(`input`, `output`, `reasoning`, `cacheRead`, `cacheWrite`, `cost`).

Los caminos salen de `XDG_DATA_HOME` y `CODEX_HOME`, con los valores por
defecto de cada herramienta. Las funciones de recolección aceptan el instante
y las rutas como parámetros para poder probarlas con datos sintéticos.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

OPENAI_PROVIDER = 'openai'
STATE_DB_PATTERN = re.compile(r'state_(\d+)\.sqlite')


def _empty_result(error=None):
    return {
        'available': False,
        'error': error,
        'today': None,
        'total': None,
        'sessions': None,
    }


def local_midnight_ms(now_ms):
    """Inicio del día local del instante dado, en milisegundos epoch."""
    local = datetime.fromtimestamp(now_ms / 1000)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp() * 1000)


def _readonly_uri(path):
    # `quote` deja las barras y escapa espacios, `?` o `#` del camino.
    return 'file:' + quote(str(path)) + '?mode=ro'


def _connect_readonly(path):
    return sqlite3.connect(_readonly_uri(path), uri=True, timeout=2.0)


def _opencode_db_path():
    base = os.environ.get('XDG_DATA_HOME') or os.path.join(
        os.path.expanduser('~'), '.local', 'share')
    return Path(base) / 'opencode' / 'opencode.db'


def _codex_home():
    base = os.environ.get('CODEX_HOME') or os.path.join(
        os.path.expanduser('~'), '.codex')
    return Path(base)


# --- OpenCode ---------------------------------------------------------------

def _opencode_row(row):
    """Fila de agregados de `session_v2` -> bloque de tokens."""
    input_tokens, output_tokens, reasoning, cache_read, cache_write, cost = row
    return {
        'total': input_tokens + output_tokens + reasoning + cache_read + cache_write,
        'input': input_tokens,
        'output': output_tokens,
        'reasoning': reasoning,
        'cacheRead': cache_read,
        'cacheWrite': cache_write,
        'cost': round(float(cost), 6),
    }


def collect_opencode(now_ms, db_path=None):
    """Tokens de OpenCode: hoy = sesiones con actividad desde la medianoche."""
    path = Path(db_path) if db_path is not None else _opencode_db_path()
    if not path.exists():
        return _empty_result(f'no encontré {path}')

    midnight_ms = local_midnight_ms(now_ms)
    columns = ('tokens_input', 'tokens_output', 'tokens_reasoning',
               'tokens_cache_read', 'tokens_cache_write', 'cost')
    select = 'SELECT ' + ', '.join(f'COALESCE(SUM({c}), 0)' for c in columns)
    select += ', COUNT(*) FROM session_v2'

    try:
        conn = _connect_readonly(path)
        try:
            today_row = conn.execute(
                select + ' WHERE time_updated >= ?', (midnight_ms,)).fetchone()
            total_row = conn.execute(select).fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        return _empty_result(f'no pude leer opencode.db: {exc}')

    return {
        'available': True,
        'error': None,
        'today': _opencode_row(today_row[:6]),
        'total': _opencode_row(total_row[:6]),
        'sessions': {'today': today_row[6], 'total': total_row[6]},
    }


# --- OpenAI (Codex) ---------------------------------------------------------

def _state_db(home):
    """La base `state_<n>.sqlite` de mayor número que exista en Codex."""
    best = None
    best_version = -1
    for entry in sorted(home.glob('state_*.sqlite')):
        match = STATE_DB_PATTERN.fullmatch(entry.name)
        if match and int(match.group(1)) > best_version:
            best = entry
            best_version = int(match.group(1))
    return best


def _parse_timestamp(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _as_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _sum_rollout(path, midnight_sec):
    """Suma los `last_token_usage` de eventos `token_count` de hoy en un rollout.

    Devuelve el bloque de tokens, o None si el archivo no es de OpenAI o no
    tiene eventos de hoy.
    """
    totals = {'total': 0, 'input': 0, 'output': 0, 'reasoning': 0,
              'cacheRead': 0, 'cacheWrite': 0}
    provider = None
    counted = 0

    try:
        handle = open(path, 'r', encoding='utf-8', errors='replace')
    except OSError:
        return None

    with handle:
        for line in handle:
            if provider is None and 'session_meta' in line:
                try:
                    meta = json.loads(line)
                except ValueError:
                    continue
                if meta.get('type') == 'session_meta':
                    payload = meta.get('payload') or {}
                    provider = payload.get('model_provider') or OPENAI_PROVIDER
                    if provider != OPENAI_PROVIDER:
                        return None
                continue

            if '"token_count"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            payload = event.get('payload') or {}
            if event.get('type') != 'event_msg' or payload.get('type') != 'token_count':
                continue
            if provider is not None and provider != OPENAI_PROVIDER:
                continue

            when = _parse_timestamp(event.get('timestamp'))
            if when is None or when < midnight_sec:
                continue

            info = payload.get('info') or {}
            last = info.get('last_token_usage') or {}
            totals['input'] += _as_int(last.get('input_tokens'))
            totals['output'] += _as_int(last.get('output_tokens'))
            totals['reasoning'] += _as_int(last.get('reasoning_output_tokens'))
            totals['cacheRead'] += _as_int(last.get('cached_input_tokens'))
            totals['cacheWrite'] += _as_int(last.get('cache_write_input_tokens'))
            total = last.get('total_tokens')
            if total is None:
                total = _as_int(last.get('input_tokens')) + _as_int(last.get('output_tokens'))
            totals['total'] += _as_int(total)
            counted += 1

    return totals if counted else None


def _scan_rollouts_today(home, midnight_ms):
    """Recorre los rollouts modificados desde la medianoche local.

    Un archivo solo puede tener eventos de hoy si su mtime cambió hoy (cada
    evento se agrega al archivo). Devuelve (tokens_de_hoy, sesiones_con_eventos).
    """
    sessions_dir = home / 'sessions'
    if not sessions_dir.is_dir():
        return None, 0

    midnight_sec = midnight_ms / 1000.0
    mtime_floor = midnight_sec - 2
    today = {'total': 0, 'input': 0, 'output': 0, 'reasoning': 0,
             'cacheRead': 0, 'cacheWrite': 0}
    sessions = 0

    for root, _dirs, files in os.walk(sessions_dir):
        for name in files:
            if not name.endswith('.jsonl'):
                continue
            path = os.path.join(root, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if stat.st_mtime < mtime_floor:
                continue
            tokens = _sum_rollout(path, midnight_sec)
            if tokens is None:
                continue
            sessions += 1
            for key in today:
                today[key] += tokens[key]

    return today, sessions


def collect_openai(now_ms, home=None):
    """Tokens de OpenAI (Codex): hoy de los rollouts; total de `threads`."""
    home = Path(home) if home is not None else _codex_home()
    if not home.is_dir():
        return _empty_result(f'no encontré datos de Codex en {home}')

    state_db = _state_db(home)
    sessions_dir = home / 'sessions'
    if state_db is None and not sessions_dir.is_dir():
        return _empty_result(f'no encontré datos de Codex en {home}')

    midnight_ms = local_midnight_ms(now_ms)
    midnight_sec = midnight_ms // 1000

    total = None
    sessions = {'today': None, 'total': None}
    if state_db is not None:
        try:
            conn = _connect_readonly(state_db)
            try:
                row = conn.execute(
                    'SELECT COALESCE(SUM(tokens_used), 0), COUNT(*) FROM threads '
                    'WHERE model_provider = ?', (OPENAI_PROVIDER,)).fetchone()
                today_count = conn.execute(
                    'SELECT COUNT(*) FROM threads WHERE model_provider = ? '
                    'AND updated_at >= ?', (OPENAI_PROVIDER, midnight_sec)).fetchone()[0]
            finally:
                conn.close()
            total = {'total': row[0]}
            sessions = {'today': today_count, 'total': row[1]}
        except (sqlite3.Error, OSError):
            # Sin la base de threads queda el dato de hoy; el total se omite.
            total = None

    today, rollout_sessions = _scan_rollouts_today(home, midnight_ms)
    if today is not None and sessions['today'] is None:
        sessions['today'] = rollout_sessions

    return {
        'available': True,
        'error': None,
        'today': today,
        'total': total,
        'sessions': sessions,
    }


# --- Punto de entrada -------------------------------------------------------

def collect(now_ms=None, opencode_db=None, codex_home=None):
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    return {
        'generatedAt': now_ms,
        'opencode': collect_opencode(now_ms, opencode_db),
        'openai': collect_openai(now_ms, codex_home),
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    pretty = '--pretty' in args
    now_ms = int(time.time() * 1000)
    if '--now' in args:
        index = args.index('--now')
        try:
            now_ms = int(args[index + 1])
        except (IndexError, ValueError):
            sys.stderr.write('uso: token_stats.py [--pretty] [--now <ms>]\n')
            return 2

    data = collect(now_ms)
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2 if pretty else None)
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
