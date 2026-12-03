import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tracker import codex_usage as usage, engine, paths, pricing, server, stats, updater
from tracker.db import DB


FAKE = r'''
import json
import sys
import time
from pathlib import Path

mode, version, arg = sys.argv[1:]
assert arg == 'app-server'
if mode == 'crash':
    sys.exit(42)
if mode == 'hang':
    Path('ready').touch()
    time.sleep(60)
def read():
    return json.loads(sys.stdin.buffer.readline())

def reply(message):
    print(json.dumps(message), flush=True)

assert read() == {'id': 1, 'method': 'initialize', 'params': {'clientInfo': {
    'name': 'token-tracker', 'title': 'Token Tracker', 'version': version}}}
if mode == 'noise':
    sys.stdout.buffer.write(b'not json\n\xff\n')
    sys.stdout.buffer.flush()
    reply({'id': 2, 'result': 'out of order'})
    reply({'method': 'irrelevant'})
    reply({'id': True, 'error': 'irrelevant'})
if mode in ('line-limit', 'total-limit'):
    for _ in range(17):
        sys.stdout.buffer.write(b'x' * (1024 * 1024) + (b'\n' if mode == 'total-limit' else b''))
        sys.stdout.buffer.flush()
reply({'id': 1, 'result': {}})
assert read() == {'method': 'initialized'}
assert read() == {'id': 2, 'method': 'account/usage/read'}
if mode == 'error':
    reply({'id': 2, 'error': {'message': 'secret child output'}})
else:
    result = {'summary': {'lifetimeTokens': 42, 'extra': 99},
              'dailyUsageBuckets': [{'startDate': '2024-02-29', 'tokens': 7, 'extra': 99}]}
    if mode == 'null':
        result = {'summary': {'lifetimeTokens': None}, 'dailyUsageBuckets': None}
    elif mode == 'bool':
        result['summary']['lifetimeTokens'] = True
    elif mode == 'negative':
        result['dailyUsageBuckets'][0]['tokens'] = -1
    elif mode == 'float':
        result['dailyUsageBuckets'][0]['tokens'] = 1.0
    elif mode == 'date':
        result['dailyUsageBuckets'][0]['startDate'] = '2025-02-29'
    elif mode == 'buckets':
        result['dailyUsageBuckets'] = {}
    reply({'id': 2, 'result': result})
assert not sys.stdin.buffer.read()
'''


class CodexUsage(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.script = self.root / 'fake_server.py'
        self.script.write_text(FAKE, encoding='utf-8')
        stack.enter_context(patch.dict(os.environ, {'TOKENTRACKER_HOME': str(self.root),
                                                   'CODEX_HOME': str(self.root)}))
        stack.enter_context(patch.object(paths, '_last_good', None))
        stack.enter_context(patch.object(engine.ollama, 'start'))
        stack.enter_context(patch.object(engine.ollama, 'stop'))
        stack.enter_context(patch.object(engine.sources, 'load'))
        self.db = DB(self.root / 'tracker.sqlite')
        stack.callback(self.db.conn.close)
        self.mode = 'ok'
        self.children = []
        self.find = stack.enter_context(patch.object(usage, '_executable', return_value=sys.executable))
        popen = subprocess.Popen

        def launch(argv, **kwargs):
            fake = isinstance(argv, list) and argv[0] == sys.executable
            if fake:
                argv = [sys.executable, '-I', str(self.script), self.mode, updater.local_version(), *argv[1:]]
            proc = popen(argv, **kwargs)
            if fake:
                self.children.append(proc)
            return proc

        stack.enter_context(patch.object(usage.subprocess, 'Popen', side_effect=launch))
        stack.enter_context(patch.object(usage, 'GRACE', .3))

    def opt_in(self):
        self.assertTrue(paths.update_config(lambda cfg: cfg.update({usage.KEY: True})))

    def wait_for(self, predicate):
        until = time.monotonic() + 5
        while not predicate():
            self.assertLess(time.monotonic(), until, 'timed out waiting for fake')
            time.sleep(.02)

    def assert_reaped(self):
        child = self.children[-1]
        self.assertIsNotNone(child.returncode)
        self.assertTrue(child.stdin.closed)
        self.assertTrue(child.stdout.closed)

    def test_success_and_noise(self):
        self.opt_in()
        for self.mode in ('ok', 'noise', 'null'):
            with self.subTest(mode=self.mode):
                before = time.time()
                usage.fetch_account(self.db)
                self.assert_reaped()
                value = self.db.get_kv(usage.KEY)
                fetched_at = value.pop('fetched_at')
                self.assertLessEqual(before, fetched_at)
                self.assertEqual(value, {'lifetime': None, 'days': []} if self.mode == 'null' else
                                 {'lifetime': 42, 'days': [['2024-02-29', 7]]})
                self.assertIsNone(self.db.get_kv(usage.KEY + '_error'))

    def test_errors_keep_last_good_and_reap(self):
        self.opt_in()
        usage.fetch_account(self.db)
        previous = self.db.get_kv(usage.KEY)
        self.assertIsNotNone(previous)
        for self.mode in ('error', 'crash', 'bool', 'negative', 'float', 'date', 'buckets',
                          'line-limit', 'total-limit'):
            with self.subTest(mode=self.mode):
                usage.fetch_account(self.db)
                self.assert_reaped()
                self.assertEqual(self.db.get_kv(usage.KEY), previous)
                self.assertEqual(self.db.get_kv(usage.KEY + '_error'), 'Codex 계정 사용량을 가져오지 못했어요.')

    def test_deadline_when_child_is_silent(self):
        self.opt_in()
        self.mode = 'hang'
        start = time.monotonic()
        with patch.object(usage, 'DEADLINE', .6):
            usage.fetch_account(self.db)
        self.assertTrue((self.root / 'ready').exists())
        self.assertLess(time.monotonic() - start, 4)
        self.assert_reaped()
        self.assertIsNotNone(self.db.get_kv(usage.KEY + '_error'))

    def test_not_found_and_failed_attempt_throttled_across_engine_restart(self):
        self.opt_in()
        self.find.return_value = None
        for i in range(2):
            app = engine.Engine(self.db)
            try:
                app.configure_codex_usage(paths.load_config())
                self.wait_for(lambda: self.db.get_kv(usage.KEY + '_error'))
            finally:
                app.stop()
            if i == 0:
                attempted = self.db.get_kv(usage.KEY + '_attempted_at')
        self.assertEqual(self.db.get_kv(usage.KEY + '_error'), '설치된 Codex를 찾지 못했어요.')
        self.assertEqual(self.db.get_kv(usage.KEY + '_attempted_at'), attempted)
        self.find.assert_called_once()
        self.assertFalse(self.children)

    def test_off_by_default_and_disable_or_stop_cancels_running_child(self):
        app = engine.Engine(self.db)
        self.addCleanup(app.stop)
        with patch.object(app, '_loop'):
            app.start()
        usage.fetch_account(self.db)
        self.find.assert_not_called()
        self.assertIsNone(app._codex_thread)
        self.opt_in()
        self.mode = 'hang'
        for disable in (True, False):
            with self.subTest(disable=disable), patch.object(usage, 'GRACE', 5):
                self.db.set_kv(usage.KEY + '_attempted_at', 0)
                ready = self.root / 'ready'
                ready.unlink(missing_ok=True)
                app.configure_codex_usage(paths.load_config())
                self.wait_for(ready.exists)
                thread = app._codex_thread
                start = time.monotonic()
                if disable:
                    self.assertTrue(paths.update_config(lambda cfg: cfg.update({usage.KEY: False})))
                    app.configure_codex_usage(paths.load_config())
                    thread.join(timeout=3)
                    self.opt_in()
                else:
                    app.stop()
                self.assertFalse(thread.is_alive())
                self.assertLess(time.monotonic() - start, 3)
                self.assert_reaped()
                self.assertIsNone(self.db.get_kv(usage.KEY + '_error'))

    @unittest.skipUnless(os.name == 'nt', 'Windows npm shim')
    def test_cmd_shim_with_spaces_and_shell_characters_in_path(self):
        self.opt_in()
        folder = self.root / 'fake & 100% launcher'
        folder.mkdir()
        shim = folder / 'fake-launcher.cmd'
        shim.write_text(f'@"{sys.executable}" -I "%~dp0..\\fake_server.py" ok {updater.local_version()} %*\n',
                        encoding='utf-8')
        self.find.return_value = str(shim)
        usage.fetch_account(self.db)
        self.assertEqual(self.db.get_kv(usage.KEY)['lifetime'], 42)

    def test_unknown_work_state_and_exclusive_lock(self):
        state = self.root / 'state_5.sqlite'
        self.assertIsNone(usage.work_sessions())
        self.assertFalse(state.exists())
        with closing(sqlite3.connect(state)) as conn:
            self.assertIsNone(usage.work_sessions())
            conn.execute('CREATE TABLE threads (id TEXT)')
            self.assertIsNone(usage.work_sessions())
            conn.execute('ALTER TABLE threads ADD COLUMN originator TEXT')
            conn.commit()
            self.assertEqual(usage.work_sessions(), set())
            conn.execute('BEGIN EXCLUSIVE')
            self.assertIsNone(usage.local_split(self.db, time.time()))
            conn.rollback()

    def test_local_split_filters_and_does_not_change_existing_totals(self):
        now = datetime(2026, 6, 9, 8, tzinfo=timezone.utc).timestamp()
        with closing(sqlite3.connect(self.root / 'state_5.sqlite')) as conn:
            conn.execute('CREATE TABLE threads (id TEXT, originator TEXT, extra TEXT)')
            conn.executemany('INSERT INTO threads VALUES (?, ?, NULL)',
                             [('work', 'codex_work_desktop'), ('plain', 'codex_desktop')])
            conn.commit()

        def row(uid, session, ts, source='codex', model='gpt-5'):
            return dict(uid=uid, source=source, model=model, session=session, ts=ts,
                        input=10, output=2, cache_write=3, cache_read=5, reasoning=2)

        self.db.upsert_records([row('x:a', 'work', now, model='deepseek-v4-pro'),
                                row('x:b', 'work', now - 7 * 86400),
                                row('x:c', 'plain', now - 7 * 86400 - 1),
                                row('x:d', 'unknown', now - 30 * 86400, model='unpriced-fake'),
                                row('c:e', 'work', now), row('x:f', 'work', now + 1),
                                row('x:g', 'work', now - 30 * 86400 - 1),
                                row('x:h', 'work', now, source='claude')])
        with patch.object(stats.time, 'time', return_value=now):
            before = stats.dashboard(self.db, sources=['codex'])
            local = usage.local_split(self.db, now)
            self.assertEqual(stats.dashboard(self.db, sources=['codex']), before)
        self.assertEqual(before['today']['codex']['tokens'], 40)
        self.assertEqual(local['work']['last7']['tokens'], 40)
        self.assertEqual(local['work']['last30'], local['work']['last7'])
        self.assertEqual(local['codex']['last7']['tokens'], 0)
        self.assertEqual(local['codex']['last30']['tokens'], 40)
        counts = dict(input=10, output=2, cache_write=3, cache_read=5)
        self.assertAlmostEqual(local['work']['last7']['cost'], pricing.cost('gpt-5', peak=False, **counts)
                               + pricing.cost('deepseek-v4-pro', peak=True, **counts))
        self.assertAlmostEqual(local['codex']['last30']['cost'], pricing.cost('gpt-5', peak=False, **counts))

    def handler(self, path):
        app = Mock(db=self.db, snapshot={'limits': {'codex': {}}})
        cls = server.make_handler(app)
        request = cls.__new__(cls)
        request.path = path
        request.headers = {'Host': '127.0.0.1:8765'}
        request.server = SimpleNamespace(server_address=('127.0.0.1', 8765))
        request._send = Mock()
        return request, app

    def test_endpoint_sums_sparse_calendar_days_and_hides_cache_when_off(self):
        days = [['2026-01-02', 20], ['2026-01-31', 5], ['2026-01-01', 99], ['2026-01-25', 7], ['2026-01-24', 9]]
        self.db.set_kv(usage.KEY, {'fetched_at': 123, 'lifetime': 142, 'days': days})
        self.db.set_kv(usage.KEY + '_error', '조회 실패')
        request, _ = self.handler('/api/codex-usage')
        request.do_GET()
        request._send.assert_called_with(200, {'local': None, 'account': {
            'enabled': False, 'fetched_at': None, 'error': None, 'lifetime': None,
            'last7': None, 'last30': None, 'last_day': None}})
        self.opt_in()
        request.do_GET()
        request._send.assert_called_with(200, {'local': None, 'account': {
            'enabled': True, 'fetched_at': 123, 'error': '조회 실패', 'lifetime': 142,
            'last7': 12, 'last30': 41, 'last_day': '2026-01-31'}})

    def test_settings_requires_boolean_and_applies_only_after_save(self):
        request, app = self.handler('/api/settings')
        request.do_GET()
        self.assertIs(request._send.call_args.args[1][usage.KEY], False)
        for invalid in (1, 'true', None):
            request._body = Mock(return_value={usage.KEY: invalid})
            request.do_POST()
            request._send.assert_called_with(200, {'ok': True})
        self.assertIs(paths.load_config()[usage.KEY], False)
        app.configure_codex_usage.assert_not_called()
        request._body = Mock(return_value={usage.KEY: True})
        with patch.object(paths, 'save_config', return_value=False):
            request.do_POST()
        self.assertEqual(request._send.call_args.args[0], 500)
        app.configure_codex_usage.assert_not_called()
        request.do_POST()
        self.assertIs(paths.load_config()[usage.KEY], True)
        app.configure_codex_usage.assert_called_once()
        request.do_GET()
        self.assertIs(request._send.call_args.args[1][usage.KEY], True)


if __name__ == '__main__':
    unittest.main()
