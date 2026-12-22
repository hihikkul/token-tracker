"""Codex packs old sessions into .jsonl.zst. gzip stands in for zstd, so no extra package is needed."""
import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tracker import collectors
from tracker.db import DB

SID = '01234567-89ab-cdef-0123-456789abcdef'
GZIP = (lambda path: gzip.open(path, 'rb')), gzip.BadGzipFile


def event(total, second):
    return {'type': 'event_msg', 'timestamp': f'2026-12-01T00:00:{second:02d}Z', 'payload': {
        'type': 'token_count', 'info': {'total_token_usage': {
            'input_tokens': total - 10, 'output_tokens': 10, 'total_tokens': total}},
        'rate_limits': {'primary': {'used_percent': 50, 'window_minutes': 300, 'resets_at': 1796083200}}}}


LOG = [{'type': 'session_meta', 'payload': {'id': SID, 'cwd': '/work/demo'}},
       {'type': 'turn_context', 'payload': {'model': 'gpt-6-luna'}},
       {'type': 'response_item', 'payload': {'text': 'not needed'}}, event(100, 1), event(250, 2)]


class PackedCodexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / 'sessions'
        self.dir.mkdir()
        self.db = DB(Path(tmp.name) / 'usage.db')
        self.addCleanup(self.db.conn.close)
        self.codec = GZIP
        for target, name, value in ((collectors.paths, 'codex_session_dirs', lambda *a, **k: [self.dir]),
                                    (collectors.ripple, 'chatgpt_snapshots', lambda *a, **k: []),
                                    (collectors.ripple, 'account_timeline', lambda *a, **k: []),
                                    (collectors, '_zstd', lambda: self.codec)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def path(self, packed, sid=SID):
        return self.dir / f'rollout-2026-12-01T00-00-00-{sid}.jsonl{".zst" if packed else ""}'

    def write(self, packed, log=LOG, sid=SID):
        data = ''.join(json.dumps(o) + '\n' for o in log).encode()
        self.path(packed, sid).write_bytes(gzip.compress(data) if packed else data)

    def scan(self):
        report = {}
        collectors.scan_codex(self.db, report)
        return report['codex']

    def rows(self):
        return [tuple(r.values()) for r in self.db.query('SELECT * FROM records ORDER BY uid')]

    def test_packed_log_gives_the_same_records_as_a_plain_one(self):
        self.write(True)
        self.scan()
        packed = self.rows()
        self.assertEqual(sum(r['input'] + r['output'] for r in self.db.query('SELECT * FROM records')), 250)
        self.assertEqual(self.db.get_kv('codex_limits_by_account') or {}, {})  # old quota is not current
        self.db.conn.execute('DELETE FROM records')
        self.path(True).unlink()
        self.write(False)
        self.scan()
        self.assertEqual(self.rows(), packed)

    def test_packing_a_counted_log_changes_nothing(self):
        self.write(False)
        self.scan()
        before = self.rows()
        self.path(False).unlink()
        self.write(True)
        self.scan()
        self.assertEqual(self.rows(), before)

    def test_usage_added_before_packing_is_filled_in(self):
        self.write(False, LOG[:4])
        self.scan()
        self.path(False).unlink()
        self.write(True)
        self.scan()
        self.assertEqual(sum(r['input'] + r['output'] for r in self.db.query('SELECT * FROM records')), 250)

    def test_unchanged_archive_is_not_unpacked_again(self):
        self.write(True)
        self.scan()
        self.codec = (lambda path: self.fail('unpacked again')), gzip.BadGzipFile
        self.scan()

    def test_damaged_archive_is_skipped_once_and_others_still_count(self):
        self.path(True, 'f' + SID[1:]).write_bytes(b'not an archive')
        self.write(True)
        self.assertEqual(self.scan()['skipped'], 1)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.scan()['skipped'], 0)

    def test_archives_wait_without_zstd_or_time(self):
        self.write(True)
        self.codec = None
        report = self.scan()
        self.assertEqual((report['packed_waiting'], report['packed_support'], self.rows()), (1, False, []))
        self.codec = GZIP
        with patch.object(collectors, 'PACKED_SECONDS', -1):
            self.assertEqual(self.scan()['packed_waiting'], 1)
        self.assertEqual(self.scan()['packed_waiting'], 0)
        self.assertEqual(len(self.rows()), 2)


if __name__ == '__main__':
    unittest.main()
