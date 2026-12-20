#!/usr/bin/env python3
"""Tests del ayudante token_stats.py, fuera del shell.

Se ejecutan con:  python3 -m unittest discover -s test -p '*_test.py'
o directamente:  python3 test/token_stats_test.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'extension' / 'helper'))

import token_stats  # noqa: E402

NOW = datetime(2026, 12, 18, 10, 0, 0)
NOW_MS = int(NOW.timestamp() * 1000)
MIDNIGHT = datetime(2026, 12, 18, 0, 0, 0)
MIDNIGHT_MS = int(MIDNIGHT.timestamp() * 1000)
DAY_MS = 24 * 60 * 60 * 1000


def iso_utc(local_dt: datetime) -> str:
    """Instante local -> ISO 8601 UTC con milisegundos, como los rollouts."""
    return local_dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + \
        f'{local_dt.microsecond // 1000:03d}Z'


def make_opencode_db(path: Path, sessions: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute('''CREATE TABLE session_v2 (
        id TEXT PRIMARY KEY, cost REAL NOT NULL DEFAULT 0,
        tokens_input INTEGER NOT NULL DEFAULT 0,
        tokens_output INTEGER NOT NULL DEFAULT 0,
        tokens_reasoning INTEGER NOT NULL DEFAULT 0,
        tokens_cache_read INTEGER NOT NULL DEFAULT 0,
        tokens_cache_write INTEGER NOT NULL DEFAULT 0,
        time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL)''')
    for row in sessions:
        con.execute(
            'INSERT INTO session_v2 (id, tokens_input, tokens_output, tokens_reasoning, '
            'tokens_cache_read, tokens_cache_write, cost, time_created, time_updated) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (row['id'], row['input'], row['output'], row['reasoning'],
             row['cache_read'], row['cache_write'], row['cost'],
             row['created'], row['updated']))
    con.commit()
    con.close()


def session(id, input=0, output=0, reasoning=0, cache_read=0, cache_write=0,
            cost=0.0, updated=0, created=None):
    return {'id': id, 'input': input, 'output': output, 'reasoning': reasoning,
            'cache_read': cache_read, 'cache_write': cache_write, 'cost': cost,
            'created': updated if created is None else created, 'updated': updated}


def make_threads_db(path: Path, threads: list[tuple]) -> None:
    """threads: (id, model_provider, tokens_used, updated_at segundos)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute('''CREATE TABLE threads (
        id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
        source TEXT NOT NULL DEFAULT '', model_provider TEXT NOT NULL,
        cwd TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
        sandbox_policy TEXT NOT NULL DEFAULT '', approval_mode TEXT NOT NULL DEFAULT '',
        tokens_used INTEGER NOT NULL DEFAULT 0)''')
    for thread_id, provider, tokens_used, updated_at in threads:
        con.execute(
            'INSERT INTO threads (id, created_at, updated_at, model_provider, tokens_used) '
            'VALUES (?, ?, ?, ?, ?)',
            (thread_id, updated_at, updated_at, provider, tokens_used))
    con.commit()
    con.close()


def meta_line(provider: str) -> dict:
    return {'type': 'session_meta', 'payload': {'model_provider': provider}}


def token_line(when: datetime, last: dict) -> dict:
    return {'timestamp': iso_utc(when), 'type': 'event_msg',
            'payload': {'type': 'token_count', 'info': {'last_token_usage': last}}}


def usage(input=0, cached=0, output=0, reasoning=0, total=None, cache_write=0) -> dict:
    return {'input_tokens': input, 'cached_input_tokens': cached,
            'cache_write_input_tokens': cache_write, 'output_tokens': output,
            'reasoning_output_tokens': reasoning,
            'total_tokens': input + output if total is None else total}


def write_rollout(path: Path, lines: list[dict], mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        for line in lines:
            handle.write(json.dumps(line) + '\n')
    os.utime(path, (mtime, mtime))


class OpenCodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'opencode.db'

    def test_today_counts_sessions_updated_since_local_midnight(self):
        make_opencode_db(self.db, [
            session('hoy', input=1000, output=100, reasoning=50,
                    cache_read=20, cache_write=5, cost=0.5,
                    updated=MIDNIGHT_MS + 1000),
            session('justo_antes', input=7, output=3, cost=1.25,
                    updated=MIDNIGHT_MS - 1),
            session('vieja', input=10, output=1, updated=MIDNIGHT_MS - DAY_MS),
        ])
        data = token_stats.collect_opencode(NOW_MS, self.db)

        self.assertTrue(data['available'])
        self.assertIsNone(data['error'])
        self.assertEqual(data['today'], {
            'total': 1175, 'input': 1000, 'output': 100, 'reasoning': 50,
            'cacheRead': 20, 'cacheWrite': 5, 'cost': 0.5})
        self.assertEqual(data['total']['total'], 1196)
        self.assertEqual(data['total']['input'], 1017)
        self.assertEqual(data['total']['cost'], 1.75)
        self.assertEqual(data['sessions'], {'today': 1, 'total': 3})

    def test_reads_live_wal_data_without_touching_the_database(self):
        make_opencode_db(self.db, [])
        writer = sqlite3.connect(self.db)
        self.addCleanup(writer.close)
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute(
            "INSERT INTO session_v2 (id, tokens_input, time_created, time_updated) "
            "VALUES ('wal', 42, 1, ?)", (MIDNIGHT_MS + 5,))
        writer.commit()
        self.assertTrue(Path(str(self.db) + '-wal').exists())

        data = token_stats.collect_opencode(NOW_MS, self.db)

        self.assertTrue(data['available'], data.get('error'))
        self.assertEqual(data['today']['total'], 42)

    def test_missing_database_reports_error(self):
        data = token_stats.collect_opencode(NOW_MS, self.db)

        self.assertFalse(data['available'])
        self.assertIn('opencode', data['error'])
        self.assertIsNone(data['today'])

    def test_unexpected_schema_reports_error_instead_of_crashing(self):
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE otra (x)')
        con.commit()
        con.close()

        data = token_stats.collect_opencode(NOW_MS, self.db)

        self.assertFalse(data['available'])
        self.assertTrue(data['error'])


class OpenAITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'codex'

    def _standard_home(self):
        make_threads_db(self.home / 'state_5.sqlite', [
            ('t1', 'openai', 183795, MIDNIGHT_MS // 1000 + 60),
            ('t2', 'openai', 1000, MIDNIGHT_MS // 1000 - 600),
            ('t3', 'opencode-go', 50000, MIDNIGHT_MS // 1000 + 60),
        ])
        day = self.home / 'sessions' / '2026' / '12' / '18'
        write_rollout(day / 'rollout-hoy.jsonl', [
            meta_line('openai'),
            {'timestamp': iso_utc(NOW), 'type': 'response_item',
             'payload': {'type': 'message', 'content': 'token_count mencionado en texto'}},
            token_line(MIDNIGHT, usage(input=5, output=2)),
            token_line(NOW.replace(hour=9), usage(input=2000, cached=1500, output=40, reasoning=10)),
            token_line(NOW.replace(hour=9, minute=30), usage(input=250, output=50)),
            token_line(MIDNIGHT - datetime.resolution, usage(input=4000, output=1000)),
        ], NOW.timestamp())
        write_rollout(day / 'rollout-open-code-go.jsonl', [
            meta_line('opencode-go'),
            token_line(NOW.replace(hour=9), usage(input=99999)),
        ], NOW.timestamp())
        write_rollout(self.home / 'sessions' / '2026' / '12' / '17' / 'rollout-ayer.jsonl', [
            meta_line('openai'),
            token_line(MIDNIGHT - datetime.resolution * 10, usage(input=88888)),
        ], (MIDNIGHT_MS // 1000) - 3600)

    def test_today_sums_openai_token_count_events_since_midnight(self):
        self._standard_home()
        data = token_stats.collect_openai(NOW_MS, self.home)

        self.assertTrue(data['available'])
        self.assertIsNone(data['error'])
        self.assertEqual(data['today'], {
            'total': 2347, 'input': 2255, 'output': 92, 'reasoning': 10,
            'cacheRead': 1500, 'cacheWrite': 0})
        self.assertEqual(data['total'], {'total': 184795})
        self.assertEqual(data['sessions'], {'today': 1, 'total': 2})

    def test_rollouts_work_without_state_database(self):
        day = self.home / 'sessions' / '2026' / '12' / '18'
        write_rollout(day / 'rollout-hoy.jsonl', [
            meta_line('openai'),
            token_line(NOW, usage(input=30, output=2)),
        ], NOW.timestamp())

        data = token_stats.collect_openai(NOW_MS, self.home)

        self.assertTrue(data['available'])
        self.assertIsNone(data['total'])
        self.assertEqual(data['today']['total'], 32)
        self.assertEqual(data['sessions'], {'today': 1, 'total': None})

    def test_missing_codex_home_reports_error(self):
        data = token_stats.collect_openai(NOW_MS, self.home)

        self.assertFalse(data['available'])
        self.assertIn('Codex', data['error'])
        self.assertIsNone(data['today'])


class CollectTests(unittest.TestCase):
    def test_collect_has_both_sources_and_generated_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'nada'
            data = token_stats.collect(NOW_MS, missing / 'opencode.db', missing)

        self.assertEqual(data['generatedAt'], NOW_MS)
        self.assertFalse(data['opencode']['available'])
        self.assertFalse(data['openai']['available'])

    def test_cli_reads_xdg_and_codex_home_from_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            now = datetime.now()
            now_ms = int(now.timestamp() * 1000)
            midnight_ms = int(now.replace(hour=0, minute=0, second=0, microsecond=0)
                               .timestamp() * 1000)
            make_opencode_db(tmp / 'xdg' / 'opencode' / 'opencode.db', [
                session('hoy', input=42, updated=max(midnight_ms, now_ms - 1000)),
            ])
            write_rollout(
                tmp / 'codex' / 'sessions' / '2026' / '12' / '18' / 'rollout-x.jsonl',
                [meta_line('openai'), token_line(now, usage(input=30, output=2))],
                now.timestamp())
            env = dict(os.environ,
                       XDG_DATA_HOME=str(tmp / 'xdg'),
                       CODEX_HOME=str(tmp / 'codex'))

            out = subprocess.check_output(
                [sys.executable, str(ROOT / 'extension' / 'helper' / 'token_stats.py')],
                env=env, text=True)
            data = json.loads(out)

        self.assertEqual(data['opencode']['today']['total'], 42)
        self.assertEqual(data['openai']['today']['total'], 32)
        self.assertEqual(data['openai']['today']['input'], 30)


if __name__ == '__main__':
    unittest.main()
