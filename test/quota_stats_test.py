#!/usr/bin/env python3
"""Tests del ayudante quota_stats.py, fuera del shell y sin red real.

Se ejecutan con:  python3 -m unittest discover -s test -p '*_test.py'
o directamente:  python3 test/quota_stats_test.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'extension' / 'helper'))

import quota_stats  # noqa: E402

NOW_MS = 1797769358000


def write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


def make_opencode_db(path: Path, credential_value=None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute('''CREATE TABLE credential (
        id TEXT PRIMARY KEY, integration_id TEXT, label TEXT NOT NULL,
        value TEXT NOT NULL, connector_id TEXT, method_id TEXT,
        active INTEGER, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL)''')
    if credential_value is not None:
        con.execute(
            "INSERT INTO credential VALUES ('c1', 'opencode-go', 'OpenCode Go', ?, NULL, NULL, 1, 1, 1)",
            (credential_value,))
    con.commit()
    con.close()
    return path


def fake_fetch(response, calls=None):
    def fetch(url, headers):
        if calls is not None:
            calls.append((url, dict(headers)))
        if isinstance(response, Exception):
            raise response
        return response
    return fetch


OPENCODE_PAYLOAD = {
    'usage': {
        'rolling': {'status': 'ok', 'percent': 25, 'resetsAt': '2026-09-23T12:00:00Z'},
        'weekly': {'status': 'rate-limited', 'percent': 100, 'resetsAt': '2026-09-28T00:00:00Z'},
        'monthly': {'status': 'ok', 'percent': 140, 'resetsAt': 'malformed'},
    },
}

OPENAI_PAYLOAD = {
    'rate_limit': {
        'allowed': True,
        'limit_reached': False,
        'primary_window': {
            'used_percent': 4, 'limit_window_seconds': 604800, 'reset_at': 1798322683},
        'secondary_window': None,
    },
    'credits': {'balance': None, 'unlimited': False},
    'rate_limit_reset_credits': {'available_count': 1, 'applicable_available_count': 0},
}


class OpenCodeParseTests(unittest.TestCase):
    def test_maps_consumption_to_clamped_remaining_percentages(self):
        windows = quota_stats.parse_opencode_windows(OPENCODE_PAYLOAD)

        self.assertEqual(windows['rolling'], {
            'remainingPercent': 75, 'usedPercent': 25, 'status': 'ok',
            'resetsAt': '2026-09-23T12:00:00Z'})
        self.assertEqual(windows['weekly'], {
            'remainingPercent': 0, 'usedPercent': 100, 'status': 'rate-limited',
            'resetsAt': '2026-09-28T00:00:00Z'})
        self.assertEqual(windows['monthly'], {
            'remainingPercent': 0, 'usedPercent': 140, 'status': 'ok',
            'resetsAt': None})

    def test_malformed_or_missing_fields_stay_unavailable(self):
        windows = quota_stats.parse_opencode_windows({
            'usage': {
                'rolling': {'status': 4, 'percent': '25', 'resetsAt': 'not-a-date'},
                'weekly': None,
                'monthly': {'status': '', 'percent': float('nan'),
                            'resetsAt': '2026-02-31T12:00:00Z'},
            },
        })

        self.assertEqual(windows['rolling'], {
            'remainingPercent': None, 'usedPercent': None, 'status': None, 'resetsAt': None})
        self.assertIsNone(windows['weekly'])
        self.assertEqual(windows['monthly'], {
            'remainingPercent': None, 'usedPercent': None, 'status': None, 'resetsAt': None})
        self.assertIsNone(quota_stats.parse_opencode_windows({}))


class OpenCodeCollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = self.root / 'auth.json'
        self.db = self.root / 'opencode.db'

    def test_prefers_api_key_from_auth_json_and_calls_usage_endpoint(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-auth'}})
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 'https://opencode.ai/zen/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-auth')
        self.assertEqual(calls[0][1]['User-Agent'], 'opencode/1.0')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 75)

    def test_falls_back_to_opencode_db_credential_table(self):
        make_opencode_db(self.db, json.dumps({'type': 'key', 'key': 'k-db'}))
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-db')

    def test_missing_credential_reports_error_without_calling_api(self):
        calls = []
        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertIn('OpenCode Go', data['error'])
        self.assertEqual(calls, [])

    def test_http_error_is_sanitized(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'super-secret-token'}})

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db,
            fake_fetch(quota_stats.QuotaError('HTTP 401')))

        self.assertFalse(data['available'])
        self.assertIn('401', data['error'])
        self.assertNotIn('super-secret-token', json.dumps(data))

    def test_response_without_windows_reports_error(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k'}})

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch({'usage': {}}))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'la API no devolvió datos de cuota')


class OpenAIParseTests(unittest.TestCase):
    def test_parses_primary_window_credits_and_limit(self):
        parsed = quota_stats.parse_openai_quota(OPENAI_PAYLOAD)

        self.assertEqual(parsed['windows']['primary'], {
            'usedPercent': 4, 'remainingPercent': 96, 'windowSeconds': 604800,
            'resetAt': 1798322683})
        self.assertIsNone(parsed['windows']['secondary'])
        self.assertEqual(parsed['credits'], {
            'balance': None, 'unlimited': False, 'available': 1, 'applicable': 0})
        self.assertIs(parsed['limitReached'], False)

    def test_limit_reached_and_secondary_window(self):
        parsed = quota_stats.parse_openai_quota({
            'rate_limit': {
                'limit_reached': True,
                'primary_window': {'used_percent': 100, 'limit_window_seconds': 18000},
                'secondary_window': {'used_percent': 60, 'limit_window_seconds': 604800,
                                     'reset_at': 1900000000},
            },
        })

        self.assertIs(parsed['limitReached'], True)
        self.assertEqual(parsed['windows']['primary']['remainingPercent'], 0)
        self.assertEqual(parsed['windows']['secondary']['remainingPercent'], 40)
        self.assertEqual(parsed['windows']['secondary']['resetAt'], 1900000000)
        self.assertIsNone(parsed['credits'])


class OpenAICollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = self.root / 'auth.json'
        self.codex_home = self.root / 'codex'

    def test_reads_oauth_entry_from_opencode_auth_and_sends_account_header(self):
        write_json(self.auth, {'openai': {
            'type': 'oauth', 'access': 'oa-access', 'accountId': 'acct-1'}})
        calls = []

        data = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][0], 'https://chatgpt.com/backend-api/wham/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-access')
        self.assertEqual(calls[0][1]['ChatGPT-Account-Id'], 'acct-1')
        self.assertEqual(calls[0][1]['User-Agent'], 'codex-cli')
        self.assertEqual(data['windows']['primary']['remainingPercent'], 96)
        self.assertIs(data['limitReached'], False)

    def test_falls_back_to_codex_auth_tokens(self):
        write_json(self.codex_home / 'auth.json', {'tokens': {
            'access_token': 'cx-access', 'account_id': 'acct-cx'}})
        calls = []

        data = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer cx-access')
        self.assertEqual(calls[0][1]['ChatGPT-Account-Id'], 'acct-cx')

    def test_missing_credential_reports_error(self):
        data = quota_stats.collect_openai(NOW_MS, self.auth, self.codex_home)

        self.assertFalse(data['available'])
        self.assertIn('OpenAI', data['error'])
        self.assertIn('Codex', data['error'])

    def test_http_error_is_sanitized(self):
        write_json(self.codex_home / 'auth.json', {'tokens': {
            'access_token': 'super-secret-token', 'account_id': 'acct-cx'}})

        data = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home,
            fake_fetch(quota_stats.QuotaError('HTTP 429')))

        self.assertFalse(data['available'])
        self.assertIn('429', data['error'])
        self.assertNotIn('super-secret-token', json.dumps(data))


class CollectAndHttpTests(unittest.TestCase):
    def test_collect_shape_uses_env_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {'XDG_DATA_HOME': tmp, 'CODEX_HOME': str(Path(tmp) / 'codex')}
            with mock.patch.dict(os.environ, env):
                data = quota_stats.collect(NOW_MS)

        self.assertEqual(data['generatedAt'], NOW_MS)
        self.assertFalse(data['opencode']['available'])
        self.assertFalse(data['openai']['available'])

    def test_http_json_error_never_leaks_body_or_token(self):
        error = HTTPError('https://example.test', 401, 'Unauthorized', {},
                          BytesIO(b'super-secret-token echoed by server'))
        with mock.patch('urllib.request.urlopen', side_effect=error):
            with self.assertRaises(quota_stats.QuotaError) as ctx:
                quota_stats._http_json('https://example.test',
                                       {'Authorization': 'Bearer super-secret-token'})

        self.assertEqual(str(ctx.exception), 'HTTP 401')
        self.assertNotIn('super-secret-token', str(ctx.exception))

    def test_http_json_network_error_is_generic(self):
        with mock.patch('urllib.request.urlopen', side_effect=URLError('offline')):
            with self.assertRaises(quota_stats.QuotaError) as ctx:
                quota_stats._http_json('https://example.test', {})

        self.assertEqual(str(ctx.exception), 'no se pudo conectar con la API')


if __name__ == '__main__':
    unittest.main()
