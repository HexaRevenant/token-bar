#!/usr/bin/env python3
"""Cuota restante de OpenCode (Console/Go) y de OpenAI (Codex) para token-bar.

Lee las credenciales locales que usan opencode y Codex (nunca las imprime ni
las guarda), consulta los endpoints oficiales de uso y devuelve JSON:

    {
      "generatedAt": <ms>,
      "opencode": {"available", "error", "windows": {"rolling", "weekly", "monthly"}},
      "openai":   {"available", "error", "windows": {"primary", "secondary"},
                   "credits", "limitReached"}
    }

Cada ventana trae `remainingPercent` (0 a 100). `--pretty` indenta la salida.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

OPENCODE_GO_URL = 'https://opencode.ai/inference/go/v1/usage'
OPENAI_USAGE_URL = 'https://chatgpt.com/backend-api/wham/usage'
REQUEST_TIMEOUT = 10
USER_AGENT_OPENCODE = 'opencode/1.0'
USER_AGENT_CODEX = 'codex-cli'
OPENCODE_WINDOWS = ('rolling', 'weekly', 'monthly')
OPENAI_WINDOWS = ('primary', 'secondary')
OPENCODE_CONSOLE_UNSUPPORTED_ERROR = (
    'la cuenta activa de OpenCode Console no usa una clave API compatible '
    'con la cuota de OpenCode Go')
OPENCODE_TERMINAL_PACKAGE = 'opencode-ai'
OPENCODE_TERMINAL_V1_VERSION = re.compile(
    r'1\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)'
    r'(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?'
    r'(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?')
OPENCODE_TERMINAL_V2_VERSION = re.compile(
    r'2\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)'
    r'(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?'
    r'(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?')


class QuotaError(Exception):
    """Fallo de consulta con un mensaje apto para mostrar (sin credenciales)."""


def _empty_opencode(error=None):
    return {'available': False, 'error': error, 'windows': None}


def _empty_openai(error=None):
    return {'available': False, 'error': error, 'windows': None,
            'credits': None, 'limitReached': None}


def _data_home():
    base = os.environ.get('XDG_DATA_HOME') or os.path.join(
        os.path.expanduser('~'), '.local', 'share')
    return Path(base)


def _default_opencode_paths():
    base = _data_home() / 'opencode'
    return base / 'auth.json', base / 'opencode.db'


def _default_credentials_path():
    override = os.environ.get('TOKEN_BAR_CREDENTIALS')
    if override:
        return Path(override)
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(
        os.path.expanduser('~'), '.config')
    return Path(base) / 'token-bar' / 'credentials.json'


def _default_codex_home():
    base = os.environ.get('CODEX_HOME') or os.path.join(
        os.path.expanduser('~'), '.codex')
    return Path(base)


def _read_json_file(path):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _valid_iso(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return value


# --- Credenciales -----------------------------------------------------------
# Se leen solo para armar la cabecera Authorization hacia el endpoint oficial.
# Ningún valor sale en errores, JSON ni logs.

def _credentials_config(config_path):
    path = Path(config_path) if config_path is not None else _default_credentials_path()
    return _read_json_file(path) or {}


def _non_empty_string(container, key):
    value = container.get(key) if isinstance(container, dict) else None
    return value if isinstance(value, str) and value else None


def _opencode_go_auth_key(auth_path):
    auth = _read_json_file(auth_path) or {}
    entry = auth.get('opencode-go')
    if isinstance(entry, dict) and entry.get('type') in ('api', 'key'):
        key = entry.get('key')
        if isinstance(key, str) and key:
            return key
    return None


def _console_db_key(value):
    """Clave API de una fila Console (`opencode`) o None si no es compatible."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    kind = parsed.get('type')
    if kind is not None and kind not in ('api', 'key'):
        return None
    key = parsed.get('key')
    return key if isinstance(key, str) and key else None


def _go_db_key(value):
    """Clave de una fila Go (`opencode-go`); conserva el formato legado."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return value
    if isinstance(parsed, dict):
        kind = parsed.get('type')
        if kind is not None and kind not in ('api', 'key'):
            return None
        key = parsed.get('key')
        return key if isinstance(key, str) and key else None
    return value


def _opencode_db_credential(db_path, *, include_console=True):
    """Devuelve (db_autoritativa, estado, clave) desde la tabla `credential`.

    Prefiere la cuenta Console (`opencode`) si existe una fila elegible
    (`active = 1` o migrada con `active` nulo) y `include_console` es verdadero
    (solo terminal V2 verificado); solo usa filas Go (`opencode-go`) elegibles
    (`active = 1` o migradas con `active` nulo) cuando no hay ninguna Console
    elegible. La DB solo deja paso a auth.json si no existe o si es una base
    anterior sin tabla `credential`. Cualquier error de lectura o SQLite falla
    cerrado.
    """
    try:
        os.stat(db_path)
    except FileNotFoundError:
        return False, 'missing', None
    except OSError:
        return True, 'missing', None

    query = (
        'SELECT value FROM credential WHERE integration_id = ? '
        'AND (active = 1 OR active IS NULL) '
        'ORDER BY active DESC, time_created DESC, id DESC LIMIT 1')
    try:
        conn = sqlite3.connect(
            'file:' + quote(str(db_path)) + '?mode=ro', uri=True, timeout=2.0)
        try:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'credential'").fetchone()
            if not has_table:
                return False, 'missing', None
            console_row = None
            if include_console:
                console_row = conn.execute(query, ('opencode',)).fetchone()
            if console_row is not None:
                key = _console_db_key(console_row[0])
                if key:
                    return True, 'console', key
                return True, 'console_unsupported', None
            go_row = conn.execute(query, ('opencode-go',)).fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return True, 'missing', None
    if go_row is None:
        return True, 'missing', None
    key = _go_db_key(go_row[0])
    if key:
        return True, 'go', key
    return True, 'missing', None


def _opencode_terminal_generation():
    """Clasifica el `opencode` del PATH: `v1`, `v2` o `unknown`."""
    path_env = os.environ.get('PATH')
    if not path_env:
        return 'unknown'
    launcher = shutil.which('opencode', path=path_env)
    if not launcher:
        return 'unknown'
    try:
        resolved = Path(launcher).resolve(strict=True)
        if not resolved.is_file():
            return 'unknown'
    except (OSError, RuntimeError):
        return 'unknown'

    manifests = []
    if resolved.parent.name == 'bin':
        manifests.append(resolved.parent.parent / 'package.json')
    manifests.append(resolved.parent / 'package.json')
    for manifest_path in manifests:
        manifest = _read_json_file(manifest_path)
        if not isinstance(manifest, dict):
            continue
        if manifest.get('name') != OPENCODE_TERMINAL_PACKAGE:
            continue
        version = manifest.get('version')
        if isinstance(version, str):
            if OPENCODE_TERMINAL_V1_VERSION.fullmatch(version):
                return 'v1'
            if OPENCODE_TERMINAL_V2_VERSION.fullmatch(version):
                return 'v2'
        return 'unknown'
    return 'unknown'


def _opencode_credential(auth_path, db_path, config_path=None):
    # config_path se conserva por compatibilidad, pero OpenCode ignora las
    # credenciales manuales de token-bar.
    generation = _opencode_terminal_generation()
    if generation == 'v1':
        # El opencode terminal 1.x guarda Go solo en auth.json. Si existe una
        # DB moderna de otro cliente, no se consulta ni se usa como respaldo.
        key = _opencode_go_auth_key(auth_path)
        if key:
            return 'go', key
        return 'missing', None
    if generation == 'unknown':
        # Sin cliente verificable, una clave Go guardada se conserva sin
        # consultar la DB de escritorio coexistente.
        key = _opencode_go_auth_key(auth_path)
        if key:
            return 'go', key
    authoritative, status, key = _opencode_db_credential(
        db_path, include_console=(generation == 'v2'))
    if authoritative:
        return status, key
    if generation == 'unknown':
        return 'missing', None
    # auth.json es la importación legada: solo cuenta si la DB no existe o no
    # tiene tabla credential, y solo para la entrada Go.
    key = _opencode_go_auth_key(auth_path)
    if key:
        return 'go', key
    return 'missing', None


def _opencode_go_key(auth_path, db_path, config_path=None):
    return _opencode_credential(auth_path, db_path, config_path)[1]


def _openai_credential(auth_path, codex_home, config_path=None):
    env_access = os.environ.get('TOKEN_BAR_OPENAI_ACCESS_TOKEN')
    if env_access:
        env_account = os.environ.get('TOKEN_BAR_OPENAI_ACCOUNT_ID')
        return env_access, env_account if env_account else None

    config = _credentials_config(config_path)
    config_access = _non_empty_string(config, 'openaiAccessToken')
    if config_access:
        return config_access, _non_empty_string(config, 'openaiAccountId')

    auth = _read_json_file(auth_path) or {}
    entry = auth.get('openai')
    if isinstance(entry, dict) and entry.get('type') == 'oauth':
        access = entry.get('access')
        if isinstance(access, str) and access:
            account = entry.get('accountId') or entry.get('account_id')
            return access, account if isinstance(account, str) and account else None

    codex_auth = _read_json_file(Path(codex_home) / 'auth.json') or {}
    tokens = codex_auth.get('tokens')
    if isinstance(tokens, dict):
        access = tokens.get('access_token')
        if isinstance(access, str) and access:
            account = tokens.get('account_id')
            return access, account if isinstance(account, str) and account else None
    return None


# --- HTTP -------------------------------------------------------------------

def _http_json(url, headers, *, unredirected_authorization=False):
    if unredirected_authorization:
        request = urllib.request.Request(url)
        for name, value in headers.items():
            if name.lower() == 'authorization':
                request.add_unredirected_header(name, value)
            else:
                request.add_header(name, value)
    else:
        request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            body = response.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        raise QuotaError(f'HTTP {exc.code}') from None
    except (urllib.error.URLError, OSError, TimeoutError):
        raise QuotaError('no se pudo conectar con la API') from None
    try:
        return json.loads(body)
    except ValueError:
        raise QuotaError('la API devolvió una respuesta inválida') from None


def _opencode_http_json(url, headers):
    # urllib no copia cabeceras unredirected al seguir una redirección: la
    # clave solo se envía a la petición oficial inicial.
    return _http_json(url, headers, unredirected_authorization=True)


# --- Parseo -----------------------------------------------------------------

def parse_opencode_windows(payload):
    """`usage.{rolling,weekly,monthly}` de OpenCode Go -> ventanas restantes."""
    usage = payload.get('usage') if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return None
    windows = {}
    for name in OPENCODE_WINDOWS:
        raw = usage.get(name)
        if not isinstance(raw, dict):
            windows[name] = None
            continue
        percent = _number(raw.get('percent'))
        status = raw.get('status')
        windows[name] = {
            'remainingPercent': None if percent is None else min(100, max(0, 100 - percent)),
            'usedPercent': percent,
            'status': status.strip() if isinstance(status, str) and status.strip() else None,
            'resetsAt': _valid_iso(raw.get('resetsAt')),
        }
    return windows


def parse_openai_quota(payload):
    """`rate_limit` de Codex -> ventanas, créditos y límite alcanzado."""
    root = payload if isinstance(payload, dict) else {}
    rate = root.get('rate_limit') if isinstance(root.get('rate_limit'), dict) else {}
    windows = {}
    for name in OPENAI_WINDOWS:
        raw = rate.get(f'{name}_window')
        if not isinstance(raw, dict):
            windows[name] = None
            continue
        used = _number(raw.get('used_percent'))
        seconds = _number(raw.get('limit_window_seconds'))
        if used is None or seconds is None:
            windows[name] = None
            continue
        windows[name] = {
            'usedPercent': used,
            'remainingPercent': min(100, max(0, 100 - used)),
            'windowSeconds': seconds,
            'resetAt': _number(raw.get('reset_at')),
        }

    credits = None
    credits_raw = root.get('credits') if isinstance(root.get('credits'), dict) else None
    reset_raw = root.get('rate_limit_reset_credits')
    reset_raw = reset_raw if isinstance(reset_raw, dict) else None
    if credits_raw is not None or reset_raw is not None:
        credits_raw = credits_raw or {}
        reset_raw = reset_raw or {}
        unlimited = credits_raw.get('unlimited')
        credits = {
            'balance': _number(credits_raw.get('balance')),
            'unlimited': unlimited if isinstance(unlimited, bool) else None,
            'available': _number(reset_raw.get('available_count')),
            'applicable': _number(reset_raw.get('applicable_available_count')),
        }

    limit_reached = rate.get('limit_reached') is True or rate.get('allowed') is False
    return {'windows': windows, 'credits': credits, 'limitReached': limit_reached}


# --- Recolección ------------------------------------------------------------

def collect_opencode(now_ms=None, auth_path=None, db_path=None, fetch=None,
                     config_path=None):
    default_auth, default_db = _default_opencode_paths()
    auth_path = Path(auth_path) if auth_path is not None else default_auth
    db_path = Path(db_path) if db_path is not None else default_db

    status, key = _opencode_credential(auth_path, db_path, config_path)
    if status == 'console_unsupported':
        return _empty_opencode(OPENCODE_CONSOLE_UNSUPPORTED_ERROR)
    if not key:
        return _empty_opencode('no encontré la credencial de OpenCode Go')

    headers = {
        'Authorization': 'Bearer ' + key,
        'Accept': 'application/json',
        'Cache-Control': 'no-cache',
        'User-Agent': USER_AGENT_OPENCODE,
    }
    try:
        payload = (fetch or _opencode_http_json)(OPENCODE_GO_URL, headers)
    except QuotaError as exc:
        return _empty_opencode(f'no se pudo consultar la cuota de OpenCode Go: {exc}')

    windows = parse_opencode_windows(payload)
    if windows is None or not any(windows.values()):
        return _empty_opencode('la API no devolvió datos de cuota')
    return {'available': True, 'error': None, 'windows': windows}


def collect_openai(now_ms=None, auth_path=None, codex_home=None, fetch=None,
                   config_path=None):
    default_auth, _ = _default_opencode_paths()
    auth_path = Path(auth_path) if auth_path is not None else default_auth
    codex_home = Path(codex_home) if codex_home is not None else _default_codex_home()

    credential = _openai_credential(auth_path, codex_home, config_path)
    if not credential:
        return _empty_openai('no encontré la credencial de OpenAI (Codex)')
    access, account = credential

    headers = {
        'Authorization': 'Bearer ' + access,
        'Accept': 'application/json',
        'Cache-Control': 'no-cache',
        'User-Agent': USER_AGENT_CODEX,
    }
    if account:
        headers['ChatGPT-Account-Id'] = account
    try:
        payload = (fetch or _http_json)(OPENAI_USAGE_URL, headers)
    except QuotaError as exc:
        return _empty_openai(f'no se pudo consultar la cuota de OpenAI (Codex): {exc}')

    parsed = parse_openai_quota(payload)
    if not any(parsed['windows'].values()):
        return _empty_openai('la API no devolvió datos de cuota')
    return {'available': True, 'error': None, **parsed}


def collect(now_ms=None):
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    return {
        'generatedAt': now_ms,
        'opencode': collect_opencode(now_ms),
        'openai': collect_openai(now_ms),
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    pretty = '--pretty' in args
    data = collect()
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2 if pretty else None)
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
