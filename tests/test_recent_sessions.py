import gzip
import json
import os
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from tracker import collectors, stats
from tracker.db import DB
from tracker.server import make_handler


TS = '2025-01-01T00:00:00Z'


def codex(kind, **fields):
    return {'type': 'event_msg', 'timestamp': TS, 'payload': {'type': kind, **fields}}


def usage(turn, rid, output, total):
    return {'type': 'token_usage_record', 'turn_id': turn, 'response_id': rid,
            'usage': {'output_tokens': output}, 'turn_token_usage': {'output_tokens': total}}


def complete(turn, duration=1000):
    return codex('task_complete', turn_id=turn, duration_ms=duration)


class SessionTimingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cc, self.cx = root / 'claude', root / 'codex'
        self.cc.mkdir()
        self.cx.mkdir()
        self.db = DB(root / 'usage.db')
        self.addCleanup(self.db.conn.close)
        for target, name, value in (
            (collectors.paths, 'claude_project_dirs', lambda *a, **k: [self.cc]),
            (collectors.paths, 'codex_session_dirs', lambda *a, **k: [self.cx]),
            (collectors, '_deepseek_configured', lambda: False),
            (collectors, '_zstd', lambda: (gzip.open, gzip.BadGzipFile)),
            (collectors.ripple, 'chatgpt_snapshots', lambda: []),
            (collectors.ripple, 'account_timeline', lambda: []),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def append(self, file, *events):
        write = gzip.open if file.suffix == '.zst' else open
        with write(file, 'at', encoding='utf-8') as f:
            for event in events:
                f.write(json.dumps(event) + '\n')

    def scan(self):
        report = {}
        collectors.scan_session_timing(self.db, report)
        return report['timing']

    def turns(self):
        return [tuple(row.values()) for row in self.db.query(
            'SELECT source, session, output, duration_ms FROM turns ORDER BY uid')]

    def test_codex_split_dedupe_abort_missing_mismatch_and_fork(self):
        path = self.cx / 'original.jsonl'
        meta = {'type': 'session_meta', 'payload': {'id': 'session-id', 'model_provider': 'openai'}}
        first = usage('first', 'r1', 10, 10)
        self.append(path, meta, first)
        self.scan()
        self.assertEqual(self.turns(), [])
        rest = [first, usage('first', 'r2', 30, 40), complete('first', 2000),
                usage('aborted', 'r1', 10, 10), codex('turn_aborted', turn_id='aborted'), complete('aborted'),
                complete('no-usage'), usage('wrong-total', 'r1', 10, 20), complete('wrong-total'),
                usage('zero-duration', 'r1', 10, 10), complete('zero-duration', 0)]
        self.append(path, *rest)
        self.scan()
        self.assertEqual(self.turns(), [('codex', 'session-id', 40, 2000)])
        # Codex chooses the session ID in the metadata (even when the fork filename differs).
        self.append(self.cx / 'fork.jsonl', meta, first, *rest, usage('new-turn', 'r3', 20, 20), complete('new-turn'))
        self.scan()
        self.assertEqual(self.turns(), [('codex', 'session-id', 40, 2000), ('codex', 'session-id', 20, 1000)])
        self.db.upsert_records([dict(uid='r', source='codex', session='session-id', ts=1735689600)])
        session, = stats.recent_sessions(self.db, days=None)
        self.assertEqual((session['tok_per_sec'], session['measured'], session['estimated']), (20, 2, False))

    def test_vendor_context_matches_codex_record_routing(self):
        self.append(self.cx / 'vendor.jsonl',
                    {'type': 'session_meta', 'payload': {'id': 'vendor', 'model_provider': 'openrouter'}},
                    {'type': 'turn_context', 'payload': {'model': 'deepseek/deepseek-v4-pro'}},
                    usage('first', 'r1', 10, 10), complete('first'))
        self.scan()
        self.assertEqual(self.turns(), [('deepseek', 'vendor', 10, 1000)])

    def test_claude_link_streaming_and_split(self):
        path = self.cc / 'local.jsonl'
        request = {'type': 'api-request', 'id': 'ref', 'timestamp': TS}

        def block(at, output, ref='ref', request_id='request-id', mid='message', model='claude-sonnet-4'):
            return {'type': 'assistant', 'requestId': request_id, 'requestRef': ref, 'timestamp': at,
                    'sessionId': 'actual-session', 'message': {'id': mid, 'model': model,
                    'usage': {'output_tokens': output}}}

        self.append(path, request, block('2025-01-01T00:00:00.250Z', 5))
        self.scan()
        self.assertEqual(self.turns(), [('claude', 'actual-session', 5, 250)])
        self.append(path, block('2025-01-01T00:00:00.750Z', 50), block('2025-01-01T00:00:01.000Z', 20),
                    block('2025-01-01T00:00:02.000Z', 900, ref='missing'),
                    block(TS, 100, mid='zero-time'))
        self.scan()
        self.assertEqual(self.turns(), [('claude', 'actual-session', 50, 1000)])
        self.append(path, block('2025-01-01T00:00:01.000Z', 100, request_id=None, mid='proxy', model='gpt-6-luna'))
        self.scan()
        self.assertEqual(self.turns()[-1], ('codex', 'actual-session', 100, 1000))

    def test_packed_backfill_keeps_existing_usage_and_quotas_and_runs_once(self):
        path = self.cx / 'archived.jsonl'
        self.append(path, {'type': 'session_meta', 'payload': {'id': 'archived'}},
                    codex('token_count', info={'total_token_usage': {'input_tokens': 100, 'total_tokens': 100}}),
                    usage('first', 'r1', 10, 10), complete('first'))
        collectors.scan_codex(self.db, {})
        self.assertEqual(self.turns(), [])
        self.db.set_kv('codex_limits_by_account', {'test': {'ts': 10}})
        self.db.set_kv('ranking_cache', {'ts': 1})
        queries = ('SELECT * FROM records ORDER BY uid', 'SELECT * FROM kv ORDER BY key')
        before = [json.dumps(self.db.query(q)).encode() for q in queries]
        packed = path.with_suffix('.jsonl.zst')
        with gzip.open(packed, 'wb') as f:
            f.write(path.read_bytes())
        path.unlink()
        collectors.scan_codex(self.db, {})  # Usage sees a known record in the archive.
        self.assertEqual(self.scan()['files'], 1)
        self.assertEqual(self.turns(), [('codex', 'archived', 10, 1000)])
        self.assertEqual([json.dumps(self.db.query(q)).encode() for q in queries], before)
        with patch.object(collectors, 'read_compressed', side_effect=AssertionError('re-read archive')):
            self.assertEqual(self.scan(), {'files': 0, 'waiting': 0, 'skipped': 0})

    def test_newest_first_when_backfill_pauses(self):
        old, new = self.cx / 'old.jsonl', self.cx / 'new.jsonl'
        for path in (old, new):
            self.append(path, usage(path.stem, 'r', 20, 20), complete(path.stem))
        os.utime(old, (10, 10))
        with patch.object(collectors, 'read_new_lines', wraps=collectors.read_new_lines) as read:
            with patch.object(collectors, 'TIMING_SECONDS', -1):
                self.assertEqual(self.scan()['waiting'], 2)
            self.scan()
            self.assertEqual([call.args[1] for call in read.call_args_list], [new, old])

    def test_resume_plain_backfill_mid_file_without_an_append(self):
        path = self.cx / 'paused.jsonl'
        self.append(path, usage('turn', 'r', 20, 20), complete('turn'))
        # Deadline check: budget setup, file start, first line, then pause before task_complete.
        with patch.object(collectors.time, 'monotonic', side_effect=[0, 0, 0, 3]):
            self.assertEqual(self.scan()['waiting'], 1)
        self.assertEqual(self.turns(), [])
        self.assertEqual(self.scan()['waiting'], 0)
        self.assertEqual(self.turns(), [('codex', 'paused', 20, 1000)])


class SessionEndpointTests(unittest.TestCase):
    def test_whole_session_cache_rate_and_endpoint_filters(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            db = DB(Path(tmp) / 'usage.db')
            stack.callback(db.conn.close)
            now = int(time.time()) - 10
            old = now - 8 * 86400
            db.upsert_records([
                dict(uid='1', ts=old, session='session', source='claude', model='claude-sonnet-4',
                     project='old <project>', input=5, cache_read=30, cache_write=5, output=11),
                dict(uid='2', ts=now, session='session', source='claude', model='claude-opus-4',
                     project='new > project', input=5, cache_read=10, cache_write=5, output=9),
                dict(uid='3', ts=now, session='session', source='codex', model='codex', output=12),
                dict(uid='4', ts=old, session='old-only', source='claude', model='claude-sonnet-4', project='old <project>'),
            ])
            db.upsert_turns([('c:1', 'claude', 'session', old, 10, 1000), ('c:2', 'claude', 'session', now, 50, 2000)])
            handler = make_handler(SimpleNamespace(db=db))
            h = handler.__new__(handler)
            h.server = SimpleNamespace(server_address=('127.0.0.1', 8765))
            h.headers = {'Host': '127.0.0.1:8765'}
            h._send = lambda code, body: (code, body)

            def get(query=''):
                h.path = '/api/sessions' + ('?' + query if query else '')
                return h.do_GET()

            with patch('tracker.server.enabled', return_value=['claude', 'codex']):
                code, rows = get(urlencode(dict(range=7, source='claude', model='claude-sonnet-4', project='old <project>')))
                self.assertEqual(code, 200)
                row, = rows
                self.assertEqual((row['models'], row['project'], row['tokens']),
                                 (['claude-sonnet-4', 'claude-opus-4'], 'new > project', 80))
                self.assertAlmostEqual(row['cache_hit'], 40/60)
                self.assertEqual((row['tok_per_sec'], row['measured'], row['estimated']), (20, 2, True))
                self.assertGreater(row['cost'], 0)
                row, = get('source=codex')[1]
                self.assertIsNone(row['cache_hit'])
                self.assertIsNone(row['tok_per_sec'])
                self.assertEqual(len(get('range=all')[1]), 3)
                self.assertEqual(get('model=missing')[1], [])
                self.assertEqual(get('model=claude-opus-4&project=old+%3Cproject%3E')[1], [])
                self.assertEqual(get('project=' + urlencode({'x': "' OR 1=1"})[2:])[1], [])
                for query in ('range=100', 'source=invalid', 'model=', 'model=%FF', 'project=%00',
                              'range=all&range=7', 'model=' + 'a' * 513, 'unexpected=1'):
                    with self.subTest(query=query[:30]):
                        self.assertEqual(get(query)[0], 400)
                db.upsert_records([dict(uid=f'x{i}', ts=now - i, session=f'x{i}', source='codex') for i in range(60)])
                rows = get('source=codex')[1]
                self.assertEqual(len(rows), 50)
                self.assertEqual([s['end'] for s in rows], sorted((s['end'] for s in rows), reverse=True))
                h.headers = {'Host': 'example.test:8765'}
                self.assertEqual(get()[0], 403)
            h.headers = {'Host': '127.0.0.1:8765'}
            with patch('tracker.server.enabled', return_value=['claude']):
                self.assertEqual(get('source=codex')[1], [])
