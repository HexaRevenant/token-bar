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
import urllib.request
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


def add_opencode_credential(db_path: Path, *, row_id: str, value: str,
                            integration_id: str = 'opencode-go',
                            active=1, time_created: int = 1,
                            time_updated: int = 1) -> None:
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO credential (id, integration_id, label, value, active, "
            "time_created, time_updated) VALUES (?, ?, 'OpenCode Go', ?, ?, ?, ?)",
            (row_id, integration_id, value, active, time_created, time_updated))
        con.commit()
    finally:
        con.close()


def make_session_only_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute('CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT)')
        con.execute("INSERT INTO session VALUES ('s1', 'session only')")
        con.commit()
    finally:
        con.close()
    return path


def opencode_payload_for_remaining(remaining):
    used = 100 - remaining
    resets = '2026-09-23T12:00:00Z'
    return {'usage': {
        'rolling': {'status': 'ok', 'percent': used, 'resetsAt': resets},
        'weekly': {'status': 'ok', 'percent': used, 'resetsAt': resets},
        'monthly': {'status': 'ok', 'percent': used, 'resetsAt': resets},
    }}


def isolated_path_dir(root: Path) -> Path:
    path_dir = root / 'isolated-path'
    path_dir.mkdir(parents=True, exist_ok=True)
    return path_dir


def make_terminal_opencode_package(
        root: Path, *, manifest_data=None, manifest_text=None,
        manifest_missing=False) -> tuple[Path, Path]:
    package_root = root / 'node_modules' / 'opencode-ai'
    bin_dir = package_root / 'bin'
    bin_dir.mkdir(parents=True, exist_ok=True)
    marker = root / 'launcher-was-executed'
    launcher = bin_dir / 'opencode.exe'
    launcher.write_text(
        '#!/bin/sh\n: > "' + str(marker) + '"\n', encoding='utf-8')
    launcher.chmod(0o755)
    manifest = package_root / 'package.json'
    if manifest_missing:
        pass
    elif manifest_text is not None:
        manifest.write_text(manifest_text, encoding='utf-8')
    elif manifest_data is not None:
        write_json(manifest, manifest_data)
    else:
        write_json(manifest, {'name': 'opencode-ai', 'version': '1.19.6'})
    path_dir = isolated_path_dir(root)
    (path_dir / 'opencode').symlink_to(launcher)
    return path_dir, package_root


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode('utf-8')

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return self._body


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
        self.credentials = self.root / 'credentials.json'
        env = mock.patch.dict(os.environ, {
            'PATH': str(isolated_path_dir(self.root)),
            'TOKEN_BAR_CREDENTIALS': str(self.credentials),
            'TOKEN_BAR_OPENCODE_GO_KEY': '',
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': '',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': '',
        })
        env.start()
        self.addCleanup(env.stop)

    def test_prefers_api_key_from_auth_json_and_calls_usage_endpoint(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-auth'}})
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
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


class OpenCodeNativeStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = self.root / 'auth.json'
        self.db = self.root / 'opencode.db'
        self.credentials = self.root / 'credentials.json'
        modern_path, _ = make_terminal_opencode_package(
            self.root,
            manifest_data={'name': 'opencode-ai', 'version': '2.0.0'})
        env = mock.patch.dict(os.environ, {
            'PATH': str(modern_path),
            'TOKEN_BAR_CREDENTIALS': str(self.credentials),
            'TOKEN_BAR_OPENCODE_GO_KEY': '',
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': '',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': '',
        })
        env.start()
        self.addCleanup(env.stop)

    def test_modern_db_credential_wins_over_stale_legacy_auth_quota(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-82'}})
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-modern',
            value=json.dumps({'type': 'key', 'key': 'k-modern-49'}))
        calls = []

        def fetch(url, headers):
            calls.append((url, dict(headers)))
            if headers['Authorization'] == 'Bearer k-legacy-82':
                return opencode_payload_for_remaining(82)
            return opencode_payload_for_remaining(49)

        data = quota_stats.collect_opencode(NOW_MS, self.auth, self.db, fetch)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-modern-49')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 49)

    def test_authoritative_db_without_go_rows_ignores_stale_legacy_auth(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-stale'}})
        make_opencode_db(self.db)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_authoritative_db_with_unusable_go_value_ignores_stale_legacy_auth(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-stale'}})
        make_opencode_db(self.db, json.dumps({'type': 'api'}))
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_legacy_auth_used_when_session_only_db_lacks_credential_table(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy'}})
        make_session_only_db(self.db)
        before = self.db.read_bytes()
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-legacy')
        self.assertEqual(self.db.read_bytes(), before)

    def test_console_api_key_wins_over_go_row_and_uses_canonical_endpoint(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-auth-82'}})
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-console-49'}),
            active=1, time_created=2)
        add_opencode_credential(
            self.db, row_id='c-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-82'}),
            active=1, time_created=3)
        calls = []

        def fetch(url, headers):
            calls.append((url, dict(headers)))
            if headers['Authorization'] == 'Bearer k-console-49':
                return opencode_payload_for_remaining(49)
            return opencode_payload_for_remaining(82)

        data = quota_stats.collect_opencode(NOW_MS, self.auth, self.db, fetch)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-console-49')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 49)

    def test_console_selection_orders_by_active_time_created_then_id(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='z-inactive', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-inactive'}),
            active=0, time_created=99, time_updated=99)
        add_opencode_credential(
            self.db, row_id='a-old-created', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-old-created'}),
            active=1, time_created=10, time_updated=999)
        add_opencode_credential(
            self.db, row_id='b-new-created', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-new-created-b'}),
            active=1, time_created=20, time_updated=500)
        add_opencode_credential(
            self.db, row_id='c-new-created', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-new-created-c'}),
            active=1, time_created=20, time_updated=1)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-new-created-c')

    def test_inactive_console_row_does_not_preempt_active_go_row(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console-inactive', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-console-inactive'}),
            active=0, time_created=99)
        add_opencode_credential(
            self.db, row_id='c-go-active', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-active'}),
            active=1, time_created=1)
        calls = []
        def fetch(url, headers):
            calls.append((url, dict(headers)))
            if headers['Authorization'] == 'Bearer k-console-inactive':
                return opencode_payload_for_remaining(49)
            return opencode_payload_for_remaining(82)

        data = quota_stats.collect_opencode(NOW_MS, self.auth, self.db, fetch)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-go-active')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)

    def test_migrated_null_active_console_row_remains_eligible(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console-migrated', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-console-migrated'}),
            active=None, time_created=7)
        add_opencode_credential(
            self.db, row_id='c-go-active', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-active'}),
            active=1, time_created=99)
        calls = []
        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db,
            fake_fetch(opencode_payload_for_remaining(49), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-console-migrated')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 49)

    def test_go_only_db_keeps_working_with_canonical_endpoint(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-only'}))
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-go-only')

    def test_legacy_auth_uses_only_go_entry_when_db_absent(self):
        write_json(self.auth, {
            'opencode': {'type': 'api', 'key': 'k-console-auth'},
            'opencode-go': {'type': 'api', 'key': 'k-go-auth'},
        })
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-go-auth')

    def test_console_oauth_fails_safe_without_falling_back_to_go_or_other_row(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console-oauth', integration_id='opencode',
            value=json.dumps({'type': 'oauth', 'access': 'oauth-secret'}),
            active=1, time_created=50)
        add_opencode_credential(
            self.db, row_id='c-console-other', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-console-other'}),
            active=1, time_created=1)
        add_opencode_credential(
            self.db, row_id='c-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-82'}),
            active=1, time_created=99)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(calls, [])
        self.assertIn('Console', data['error'])
        self.assertIn('clave API', data['error'])
        self.assertNotIn('oauth-secret', json.dumps(data))

    def test_console_credential_without_usable_api_key_fails_safe(self):
        for index, value in enumerate((json.dumps({'type': 'api'}), '{not json')):
            with self.subTest(value=value):
                db = self.root / f'unusable-console-{index}.db'
                make_opencode_db(db)
                add_opencode_credential(
                    db, row_id='c-console', integration_id='opencode',
                    value=value, active=1, time_created=50)
                add_opencode_credential(
                    db, row_id='c-go', integration_id='opencode-go',
                    value=json.dumps({'type': 'key', 'key': 'k-go-82'}),
                    active=1, time_created=99)
                calls = []

                data = quota_stats.collect_opencode(
                    NOW_MS, self.auth, db, fake_fetch(OPENCODE_PAYLOAD, calls))

                self.assertFalse(data['available'])
                self.assertEqual(calls, [])
                self.assertIn('Console', data['error'])
                self.assertIn('clave API', data['error'])

    def test_console_quota_rejection_does_not_fall_back_to_go(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-console-49'}),
            active=1, time_created=2)
        add_opencode_credential(
            self.db, row_id='c-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-82'}),
            active=1, time_created=3)
        calls = []

        def fetch(url, headers):
            calls.append((url, dict(headers)))
            if headers['Authorization'] == 'Bearer k-console-49':
                raise quota_stats.QuotaError('HTTP 401')
            return opencode_payload_for_remaining(82)

        data = quota_stats.collect_opencode(NOW_MS, self.auth, self.db, fetch)

        self.assertFalse(data['available'])
        self.assertIn('401', data['error'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-console-49')

    def test_inactive_go_only_db_is_not_a_credential(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-go-inactive',
            value=json.dumps({'type': 'key', 'key': 'k-inactive'}),
            active=0, time_created=99)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_db_selection_includes_migrated_null_active_credential(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-migrated',
            value=json.dumps({'type': 'key', 'key': 'k-migrated'}),
            active=None, time_created=7)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-migrated')

    def test_db_selection_orders_by_active_before_newer_inactive(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-inactive',
            value=json.dumps({'type': 'key', 'key': 'k-inactive'}),
            active=0, time_created=99, time_updated=99)
        add_opencode_credential(
            self.db, row_id='c-active',
            value=json.dumps({'type': 'key', 'key': 'k-active'}),
            active=1, time_created=1, time_updated=1)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-active')

    def test_db_selection_orders_by_time_created_then_id_not_time_updated(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='a',
            value=json.dumps({'type': 'key', 'key': 'k-old-created'}),
            active=1, time_created=10, time_updated=999)
        add_opencode_credential(
            self.db, row_id='c',
            value=json.dumps({'type': 'key', 'key': 'k-new-created-c'}),
            active=1, time_created=20, time_updated=1)
        add_opencode_credential(
            self.db, row_id='b',
            value=json.dumps({'type': 'key', 'key': 'k-new-created-b'}),
            active=1, time_created=20, time_updated=500)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-new-created-c')

    def test_corrupt_db_fails_closed_without_using_legacy_auth(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-stale'}})
        self.db.write_bytes(b'not a sqlite database')
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_db_directory_fails_closed_without_using_legacy_auth(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-stale'}})
        self.db.mkdir()
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_credential_table_query_error_fails_closed_without_legacy_auth(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-legacy-stale'}})
        con = sqlite3.connect(self.db)
        try:
            con.execute('CREATE TABLE credential (id TEXT PRIMARY KEY)')
            con.commit()
        finally:
            con.close()
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_db_read_does_not_mutate_database_or_create_sidecars(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c1', value=json.dumps({'type': 'key', 'key': 'k-db'}))
        before = self.db.read_bytes()
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-db')
        self.assertEqual(self.db.read_bytes(), before)
        for suffix in ('-wal', '-shm', '-journal'):
            self.assertFalse(Path(str(self.db) + suffix).exists())


class OpenCodeTerminalV1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = self.root / 'data' / 'opencode' / 'auth.json'
        self.db = self.root / 'data' / 'opencode' / 'opencode.db'
        self.credentials = self.root / 'config' / 'token-bar' / 'credentials.json'
        env = mock.patch.dict(os.environ, {
            'PATH': str(isolated_path_dir(self.root)),
            'XDG_DATA_HOME': str(self.root / 'data'),
            'TOKEN_BAR_CREDENTIALS': str(self.credentials),
            'TOKEN_BAR_OPENCODE_GO_KEY': '',
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': '',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': '',
        })
        env.start()
        self.addCleanup(env.stop)

    def _add_console_db(self, console_key='k-console-51'):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': console_key}),
            active=1, time_created=10)

    def test_terminal_v1_selects_saved_go_json_at_82_despite_console_db_at_51(self):
        make_terminal_opencode_package(self.root)
        write_json(self.auth, {
            'opencode': {'type': 'api', 'key': 'k-v1-zen'},
            'opencode-go': {'type': 'api', 'key': 'k-v1-go'},
        })
        self._add_console_db()
        add_opencode_credential(
            self.db, row_id='c-db-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-db-go-49'}),
            active=1, time_created=20)
        before = self.db.read_bytes()
        calls = []

        def fetch(url, headers):
            calls.append((url, dict(headers)))
            if headers['Authorization'] == 'Bearer k-v1-go':
                return opencode_payload_for_remaining(82)
            return opencode_payload_for_remaining(51)

        data = quota_stats.collect_opencode(NOW_MS, self.auth, self.db, fetch)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-v1-go')
        self.assertEqual(calls[0][1]['User-Agent'], 'opencode/1.0')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse((self.root / 'launcher-was-executed').exists())

    def test_terminal_v1_reads_default_xdg_data_auth_json(self):
        make_terminal_opencode_package(self.root)
        write_json(self.auth, {'opencode-go': {
            'type': 'api', 'key': 'k-v1-xdg'}})
        self._add_console_db(console_key='k-console-xdg')
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, fetch=fake_fetch(opencode_payload_for_remaining(82), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-v1-xdg')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)

    def test_terminal_v1_missing_go_json_does_not_use_db_zen_or_manual(self):
        make_terminal_opencode_package(self.root)
        write_json(self.auth, {'opencode': {'type': 'api', 'key': 'k-v1-zen'}})
        self._add_console_db()
        add_opencode_credential(
            self.db, row_id='c-db-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-db-go-82'}),
            active=1, time_created=20)
        write_json(self.credentials, {'opencodeGoKey': 'k-manual-decoy'})
        calls = []

        with mock.patch.dict(os.environ, {
                'TOKEN_BAR_OPENCODE_GO_KEY': 'k-env-decoy'}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])
        rendered = json.dumps(data)
        self.assertNotIn('k-manual-decoy', rendered)
        self.assertNotIn('k-env-decoy', rendered)

    def test_terminal_v1_unusable_go_json_does_not_use_db_or_zen(self):
        make_terminal_opencode_package(self.root)
        self._add_console_db()
        unusable_entries = (
            {'opencode-go': {'type': 'oauth', 'access': 'oauth-secret'}},
            {'opencode-go': {'type': 'api'}},
            {'opencode-go': {'type': 'api', 'key': ''}},
        )
        for index, entry in enumerate(unusable_entries):
            with self.subTest(index=index):
                write_json(self.auth, {
                    'opencode': {'type': 'api', 'key': 'k-v1-zen'},
                    **entry,
                })
                calls = []
                data = quota_stats.collect_opencode(
                    NOW_MS, self.auth, self.db,
                    fake_fetch(OPENCODE_PAYLOAD, calls))
                self.assertFalse(data['available'])
                self.assertEqual(
                    data['error'], 'no encontré la credencial de OpenCode Go')
                self.assertEqual(calls, [])
                self.assertNotIn('oauth-secret', json.dumps(data))

    def test_terminal_v1_ignores_corrupt_db_and_uses_go_json(self):
        make_terminal_opencode_package(self.root)
        write_json(self.auth, {'opencode-go': {
            'type': 'key', 'key': 'k-v1-go'}})
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self.db.write_bytes(b'not a sqlite database')
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db,
            fake_fetch(opencode_payload_for_remaining(82), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-v1-go')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)
        self.assertEqual(self.db.read_bytes(), b'not a sqlite database')
        self.assertFalse((self.root / 'launcher-was-executed').exists())

    def test_terminal_v1_detects_direct_launcher_in_package_bin(self):
        package_root = self.root / 'node_modules' / 'opencode-ai'
        bin_dir = package_root / 'bin'
        bin_dir.mkdir(parents=True)
        launcher = bin_dir / 'opencode'
        launcher.write_text('#!/bin/sh\nexit 99\n', encoding='utf-8')
        launcher.chmod(0o755)
        write_json(package_root / 'package.json',
                   {'name': 'opencode-ai', 'version': '1.19.6'})
        write_json(self.auth, {'opencode-go': {
            'type': 'api', 'key': 'k-v1-direct'}})
        self._add_console_db()
        calls = []

        with mock.patch.dict(os.environ, {'PATH': str(bin_dir)}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db,
                fake_fetch(opencode_payload_for_remaining(82), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-v1-direct')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)

    def test_opencode_ai_2x_keeps_modern_db_console_authority(self):
        make_terminal_opencode_package(
            self.root,
            manifest_data={'name': 'opencode-ai', 'version': '2.0.0'})
        write_json(self.auth, {'opencode-go': {
            'type': 'api', 'key': 'k-legacy-decoy'}})
        self._add_console_db()
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db,
            fake_fetch(opencode_payload_for_remaining(51), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-console-51')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 51)

    def test_unverified_terminal_coexistence_keeps_saved_go_json(self):
        cases = (
            ('missing', {'manifest_missing': True}),
            ('invalid_json', {'manifest_text': '{not json'}),
            ('non_object', {'manifest_data': ['not', 'an', 'object']}),
            ('wrong_name', {'manifest_data': {
                'name': 'rune', 'version': '1.19.6'}}),
            ('missing_version', {'manifest_data': {'name': 'opencode-ai'}}),
            ('unrecognized_version', {'manifest_data': {
                'name': 'opencode-ai', 'version': '1.19'}}),
            ('prefixed_version', {'manifest_data': {
                'name': 'opencode-ai', 'version': 'v1.19.6'}}),
            ('trailing_newline_version', {'manifest_data': {
                'name': 'opencode-ai', 'version': '1.19.6\n'}}),
        )
        for label, kwargs in cases:
            with self.subTest(case=label):
                case_root = self.root / label
                path_dir, _ = make_terminal_opencode_package(
                    case_root, **kwargs)
                auth = case_root / 'auth.json'
                db = case_root / 'opencode.db'
                write_json(auth, {'opencode-go': {
                    'type': 'api', 'key': 'k-legacy-decoy'}})
                make_opencode_db(db)
                add_opencode_credential(
                    db, row_id='c-console', integration_id='opencode',
                    value=json.dumps({'type': 'api', 'key': 'k-console-51'}),
                    active=1, time_created=10)
                calls = []
                with mock.patch.dict(os.environ, {'PATH': str(path_dir)}):
                    data = quota_stats.collect_opencode(
                        NOW_MS, auth, db,
                        fake_fetch(opencode_payload_for_remaining(82), calls))
                self.assertTrue(data['available'], data.get('error'))
                self.assertEqual(
                    calls[0][1]['Authorization'], 'Bearer k-legacy-decoy')
                self.assertEqual(
                    data['windows']['rolling']['remainingPercent'], 82)

    def test_unverified_terminal_saved_go_ignores_corrupt_db(self):
        path_dir = isolated_path_dir(self.root)
        (path_dir / 'opencode').symlink_to(self.root / 'missing-opencode')
        write_json(self.auth, {'opencode-go': {
            'type': 'api', 'key': 'k-unknown-saved'}})
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self.db.write_bytes(b'not a sqlite database')
        calls = []

        with mock.patch.dict(os.environ, {'PATH': str(path_dir)}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db,
                fake_fetch(opencode_payload_for_remaining(82), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-unknown-saved')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)

    def test_unverified_terminal_console_only_db_has_no_credential(self):
        cases = (
            ('missing', {'manifest_missing': True}),
            ('malformed', {'manifest_text': '{not json'}),
            ('rune', {'manifest_data': {
                'name': 'rune', 'version': '1.19.6'}}),
        )
        for label, kwargs in cases:
            with self.subTest(case=label):
                case_root = self.root / label
                path_dir, _ = make_terminal_opencode_package(
                    case_root, **kwargs)
                auth = case_root / 'auth.json'
                db = case_root / 'opencode.db'
                make_opencode_db(db)
                add_opencode_credential(
                    db, row_id='c-console', integration_id='opencode',
                    value=json.dumps({'type': 'api', 'key': 'k-console-51'}),
                    active=1, time_created=10)
                calls = []
                with mock.patch.dict(os.environ, {'PATH': str(path_dir)}):
                    data = quota_stats.collect_opencode(
                        NOW_MS, auth, db, fake_fetch(OPENCODE_PAYLOAD, calls))
                self.assertFalse(data['available'])
                self.assertEqual(
                    data['error'], 'no encontré la credencial de OpenCode Go')
                self.assertEqual(calls, [])

    def test_unverified_terminal_without_saved_go_uses_only_db_go(self):
        make_terminal_opencode_package(self.root, manifest_missing=True)
        self._add_console_db()
        add_opencode_credential(
            self.db, row_id='c-db-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-db-go-82'}),
            active=1, time_created=20)
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db,
            fake_fetch(opencode_payload_for_remaining(82), calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][0], 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-db-go-82')
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 82)

    def test_broken_opencode_path_launcher_skips_console_db(self):
        path_dir = isolated_path_dir(self.root)
        (path_dir / 'opencode').symlink_to(self.root / 'missing-opencode')
        self._add_console_db()
        calls = []

        with mock.patch.dict(os.environ, {'PATH': str(path_dir)}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db,
                fake_fetch(opencode_payload_for_remaining(51), calls))

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])


class OpenCodeHttpRequestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = self.root / 'auth.json'
        self.db = self.root / 'opencode.db'
        modern_path, _ = make_terminal_opencode_package(
            self.root,
            manifest_data={'name': 'opencode-ai', 'version': '2.0.0'})
        env = mock.patch.dict(os.environ, {
            'PATH': str(modern_path),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_default_http_sends_console_key_only_on_initial_official_request(self):
        make_opencode_db(self.db)
        add_opencode_credential(
            self.db, row_id='c-console', integration_id='opencode',
            value=json.dumps({'type': 'api', 'key': 'k-console-49'}))
        add_opencode_credential(
            self.db, row_id='c-go', integration_id='opencode-go',
            value=json.dumps({'type': 'key', 'key': 'k-go-82'}))
        requests = []

        def fake_urlopen(request, timeout=None):
            requests.append(request)
            return FakeResponse(opencode_payload_for_remaining(49))

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            data = quota_stats.collect_opencode(NOW_MS, self.auth, self.db)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(data['windows']['rolling']['remainingPercent'], 49)
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(
            request.full_url, 'https://opencode.ai/inference/go/v1/usage')
        self.assertEqual(
            request.unredirected_hdrs.get('Authorization'), 'Bearer k-console-49')
        self.assertNotIn('Authorization', request.headers)
        redirected = urllib.request.HTTPRedirectHandler().redirect_request(
            request, None, 302, 'Found', {}, 'https://other.example/collect')
        self.assertIsNotNone(redirected)
        self.assertNotIn(
            'authorization', {name.lower() for name in redirected.headers})
        self.assertNotIn(
            'authorization',
            {name.lower() for name in redirected.unredirected_hdrs})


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
        self.credentials = self.root / 'credentials.json'
        env = mock.patch.dict(os.environ, {
            'TOKEN_BAR_CREDENTIALS': str(self.credentials),
            'TOKEN_BAR_OPENCODE_GO_KEY': '',
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': '',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': '',
        })
        env.start()
        self.addCleanup(env.stop)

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

    def test_default_http_keeps_openai_request_and_regular_auth_headers(self):
        write_json(self.auth, {'openai': {
            'type': 'oauth', 'access': 'oa-access', 'accountId': 'acct-1'}})
        requests = []

        def fake_urlopen(request, timeout=None):
            requests.append(request)
            return FakeResponse(OPENAI_PAYLOAD)

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            data = quota_stats.collect_openai(NOW_MS, self.auth, self.codex_home)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.full_url, 'https://chatgpt.com/backend-api/wham/usage')
        self.assertEqual(request.headers.get('Authorization'), 'Bearer oa-access')
        self.assertEqual(request.headers.get('Chatgpt-account-id'), 'acct-1')
        self.assertIsNone(request.unredirected_hdrs.get('Authorization'))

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


class ManualCredentialsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = self.root / 'auth.json'
        self.db = self.root / 'opencode.db'
        self.codex_home = self.root / 'codex'
        self.config = self.root / 'credentials.json'
        modern_path, _ = make_terminal_opencode_package(
            self.root,
            manifest_data={'name': 'opencode-ai', 'version': '2.0.0'})
        env = mock.patch.dict(os.environ, {
            'PATH': str(modern_path),
            'TOKEN_BAR_CREDENTIALS': '',
            'TOKEN_BAR_OPENCODE_GO_KEY': '',
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': '',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': '',
        })
        env.start()
        self.addCleanup(env.stop)

    def test_ignores_manual_config_key_and_uses_modern_db_credential(self):
        write_json(self.config, {'opencodeGoKey': 'k-config-stale'})
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-auth-legacy'}})
        make_opencode_db(self.db, json.dumps({'type': 'key', 'key': 'k-db-modern'}))
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls),
            config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-db-modern')

    def test_empty_manual_opencode_key_falls_back_to_auth(self):
        write_json(self.config, {'opencodeGoKey': ''})
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-auth'}})
        calls = []

        data = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls),
            config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-auth')

    def test_env_override_is_ignored_in_favor_of_native_auth(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-auth-new'}})
        calls = []

        with mock.patch.dict(os.environ, {'TOKEN_BAR_OPENCODE_GO_KEY': 'k-env-stale'}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls),
                config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-auth-new')

    def test_stale_env_and_manual_keys_do_not_replace_missing_native_credential(self):
        write_json(self.config, {'opencodeGoKey': 'k-config-stale'})
        calls = []

        with mock.patch.dict(os.environ, {'TOKEN_BAR_OPENCODE_GO_KEY': 'k-env-stale'}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls),
                config_path=self.config)

        self.assertFalse(data['available'])
        self.assertEqual(data['error'], 'no encontré la credencial de OpenCode Go')
        self.assertEqual(calls, [])

    def test_ignores_stale_overrides_and_falls_back_to_read_only_db(self):
        write_json(self.config, {'opencodeGoKey': 'k-config-stale'})
        make_opencode_db(self.db, json.dumps({'type': 'key', 'key': 'k-db'}))
        calls = []

        with mock.patch.dict(os.environ, {'TOKEN_BAR_OPENCODE_GO_KEY': 'k-env-stale'}):
            data = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db, fake_fetch(OPENCODE_PAYLOAD, calls),
                config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k-db')

    def test_manual_openai_credentials_work_without_tool_auth(self):
        write_json(self.config, {
            'openaiAccessToken': 'oa-config', 'openaiAccountId': 'acct-config'})
        calls = []

        data = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls),
            config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][0], 'https://chatgpt.com/backend-api/wham/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-config')
        self.assertEqual(calls[0][1]['ChatGPT-Account-Id'], 'acct-config')

    def test_manual_openai_token_without_account_id_omits_header(self):
        write_json(self.config, {'openaiAccessToken': 'oa-config'})
        calls = []

        data = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls),
            config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-config')
        self.assertNotIn('ChatGPT-Account-Id', calls[0][1])

    def test_empty_manual_openai_token_falls_back_to_opencode_auth(self):
        write_json(self.config, {'openaiAccessToken': ''})
        write_json(self.auth, {'openai': {
            'type': 'oauth', 'access': 'oa-auth', 'accountId': 'acct-auth'}})
        calls = []

        data = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls),
            config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-auth')
        self.assertEqual(calls[0][1]['ChatGPT-Account-Id'], 'acct-auth')

    def test_env_openai_credentials_override_config(self):
        write_json(self.config, {
            'openaiAccessToken': 'oa-config', 'openaiAccountId': 'acct-config'})
        calls = []

        with mock.patch.dict(os.environ, {
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': 'oa-env',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': 'acct-env',
        }):
            data = quota_stats.collect_openai(
                NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls),
                config_path=self.config)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][0], 'https://chatgpt.com/backend-api/wham/usage')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-env')
        self.assertEqual(calls[0][1]['ChatGPT-Account-Id'], 'acct-env')

    def test_token_bar_credentials_env_selects_config_for_openai(self):
        custom = self.root / 'custom-credentials.json'
        write_json(custom, {'openaiAccessToken': 'oa-env-path'})
        calls = []

        with mock.patch.dict(os.environ, {'TOKEN_BAR_CREDENTIALS': str(custom)}):
            data = quota_stats.collect_openai(
                NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-env-path')

    def test_config_path_defaults_to_xdg_config_home(self):
        xdg = self.root / 'xdg'
        write_json(xdg / 'token-bar' / 'credentials.json', {
            'openaiAccessToken': 'oa-xdg'})
        calls = []

        with mock.patch.dict(os.environ, {
            'TOKEN_BAR_CREDENTIALS': '',
            'XDG_CONFIG_HOME': str(xdg),
        }):
            data = quota_stats.collect_openai(
                NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-xdg')

    def test_config_path_defaults_to_home_config(self):
        home = self.root / 'home'
        write_json(home / '.config' / 'token-bar' / 'credentials.json', {
            'openaiAccessToken': 'oa-home'})
        calls = []

        with mock.patch.dict(os.environ, {
            'TOKEN_BAR_CREDENTIALS': '',
            'XDG_CONFIG_HOME': '',
            'HOME': str(home),
        }):
            data = quota_stats.collect_openai(
                NOW_MS, self.auth, self.codex_home, fake_fetch(OPENAI_PAYLOAD, calls))

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer oa-home')

    def test_missing_or_corrupt_credentials_config_is_ignored(self):
        write_json(self.auth, {'opencode-go': {'type': 'api', 'key': 'k-auth'}})
        write_json(self.codex_home / 'auth.json', {'tokens': {
            'access_token': 'cx-access', 'account_id': 'acct-cx'}})
        corrupt = self.root / 'corrupt.json'
        corrupt.write_text('{not json', encoding='utf-8')
        not_object = self.root / 'list.json'
        write_json(not_object, ['not', 'an', 'object'])

        for path in (self.root / 'missing.json', corrupt, not_object):
            with self.subTest(config=path.name):
                opencode_calls = []
                opencode = quota_stats.collect_opencode(
                    NOW_MS, self.auth, self.db,
                    fake_fetch(OPENCODE_PAYLOAD, opencode_calls), config_path=path)
                self.assertTrue(opencode['available'], opencode.get('error'))
                self.assertEqual(
                    opencode_calls[0][1]['Authorization'], 'Bearer k-auth')

                openai_calls = []
                openai = quota_stats.collect_openai(
                    NOW_MS, self.auth, self.codex_home,
                    fake_fetch(OPENAI_PAYLOAD, openai_calls), config_path=path)
                self.assertTrue(openai['available'], openai.get('error'))
                self.assertEqual(
                    openai_calls[0][1]['Authorization'], 'Bearer cx-access')

    def test_manual_credential_values_never_appear_in_errors(self):
        write_json(self.config, {
            'opencodeGoKey': 'secret-opencode-config',
            'openaiAccessToken': 'secret-openai-config',
            'openaiAccountId': 'secret-account-config',
        })
        write_json(self.auth, {
            'opencode-go': {'type': 'api', 'key': 'secret-opencode-auth'},
            'openai': {
                'type': 'oauth', 'access': 'secret-openai-auth',
                'accountId': 'secret-account-auth',
            },
        })
        opencode = quota_stats.collect_opencode(
            NOW_MS, self.auth, self.db,
            fake_fetch(quota_stats.QuotaError('HTTP 401')),
            config_path=self.config)
        openai = quota_stats.collect_openai(
            NOW_MS, self.auth, self.codex_home,
            fake_fetch(quota_stats.QuotaError('HTTP 429')),
            config_path=self.config)

        with mock.patch.dict(os.environ, {
            'TOKEN_BAR_OPENCODE_GO_KEY': 'secret-opencode-env',
            'TOKEN_BAR_OPENAI_ACCESS_TOKEN': 'secret-openai-env',
            'TOKEN_BAR_OPENAI_ACCOUNT_ID': 'secret-account-env',
        }):
            opencode_env = quota_stats.collect_opencode(
                NOW_MS, self.auth, self.db,
                fake_fetch(quota_stats.QuotaError('HTTP 401')),
                config_path=self.config)
            openai_env = quota_stats.collect_openai(
                NOW_MS, self.auth, self.codex_home,
                fake_fetch(quota_stats.QuotaError('HTTP 429')),
                config_path=self.config)

        self.assertIn('401', opencode['error'])
        self.assertIn('429', openai['error'])
        self.assertIn('401', opencode_env['error'])
        self.assertIn('429', openai_env['error'])
        rendered = json.dumps({
            'config': [opencode, openai],
            'env': [opencode_env, openai_env],
        })
        for secret in (
            'secret-opencode-auth', 'secret-openai-auth', 'secret-account-auth',
            'secret-opencode-config', 'secret-openai-config', 'secret-account-config',
            'secret-opencode-env', 'secret-openai-env', 'secret-account-env',
        ):
            self.assertNotIn(secret, rendered)


class CollectAndHttpTests(unittest.TestCase):
    def test_collect_shape_uses_env_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                'PATH': str(isolated_path_dir(Path(tmp))),
                'XDG_DATA_HOME': tmp,
                'CODEX_HOME': str(Path(tmp) / 'codex'),
                'TOKEN_BAR_CREDENTIALS': str(Path(tmp) / 'credentials.json'),
                'TOKEN_BAR_OPENCODE_GO_KEY': '',
                'TOKEN_BAR_OPENAI_ACCESS_TOKEN': '',
                'TOKEN_BAR_OPENAI_ACCOUNT_ID': '',
            }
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
