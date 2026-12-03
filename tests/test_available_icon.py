import base64
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from unittest.mock import Mock, patch
from tracker import widget


class AvailableIcon(unittest.TestCase):
    def draw(self, limits):
        bar = widget.Widget.__new__(widget.Widget)
        bar.show = list(widget.sources.names())
        bar.live_icon = True
        bar._icon_key = object()
        bar.root = Mock()
        bar._icon_job = None
        with patch.object(bar, '_draw_taskbar_icon'):
            bar._taskbar_status(limits)
        return bar

    def test_available_ai_replaces_exhausted_weekly_claude(self):
        bar = self.draw({
            'claude': {'windows': [{'label':'5h','used_percent':14}, {'label':'Weekly','used_percent':100}]},
            'codex': {'windows': [{'label':'Weekly','used_percent':25}]},
            'antigravity': {'windows': [{'label':'gemini-pro-agent','used_percent':90}]},
        })
        self.assertEqual(bar._icon_key, (75, 'codex'))
        title = bar.root.title.call_args.args[0]
        self.assertNotIn('Weekly', title)
        self.assertNotIn('gemini-pro-agent', title)

    def test_slow_draw_drops_stale_result_and_restore_reuses_current_images(self):
        bar = self.draw({})
        bar._icons = []
        callbacks = Queue()
        started, release = threading.Event(), threading.Event()
        main = threading.get_ident()
        def schedule(ms, fn):
            self.assertEqual(threading.get_ident(), main)
            callbacks.put(fn)
        def render(key, windows):
            self.assertNotEqual(threading.get_ident(), main)
            started.set()
            self.assertTrue(release.wait(5))
            return (str(key[0]).encode(),), None
        bar.root.after.side_effect = schedule
        limits = lambda used: {'codex': {'windows': [{'used_percent': used}]}}
        with ThreadPoolExecutor(max_workers=1) as bar._icon_pool, \
                patch.object(widget.icon, 'taskbar_images', side_effect=render) as draw, \
                patch.object(widget.Win, 'ok', False), patch.object(widget.tk, 'PhotoImage') as photo:
            bar._taskbar_status(limits(10))
            self.assertTrue(started.wait(5))
            bar._taskbar_status(limits(20))
            bar._taskbar_status(limits(30))
            callbacks.get(timeout=5)()
            photo.assert_not_called()
            release.set()
            bar._icon_job.result(timeout=5)
            callbacks.get(timeout=5)()
            photo.assert_not_called()
            bar._icon_job.result(timeout=5)
            callbacks.get(timeout=5)()
            photo.assert_called_once_with(data=base64.b64encode(b'70'))
            bar.root.iconphoto.assert_called_once_with(True, photo.return_value)
            bar._restore_icon()
            self.assertEqual(bar.root.iconphoto.call_count, 2)
            self.assertEqual([call.args[0] for call in draw.call_args_list], [(90, 'codex'), (70, 'codex')])

    def test_close_does_not_wait_for_draw_or_apply_after_destroy(self):
        bar = self.draw({})
        bar.engine = Mock()
        bar._icon_pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(bar._icon_pool.shutdown)
        release, started = threading.Event(), threading.Event()
        def render(key, windows):
            started.set()
            self.assertTrue(release.wait(5))
            return (), None
        with patch.object(widget.icon, 'taskbar_images', side_effect=render):
            bar._taskbar_status({'codex': {'windows': [{'used_percent': 40}]}})
            self.assertTrue(started.wait(5))
            bar.quit()
            bar.root.destroy.assert_called_once_with()
            release.set()
            bar._icon_job.result(timeout=5)
            self.assertEqual(bar.root.after.call_count, 1)
            bar.root.iconphoto.assert_not_called()

    def test_most_remaining_wins(self):
        bar = self.draw({'codex': {'windows':[{'label':'Weekly','used_percent':25}]},
                         'antigravity': {'windows':[{'label':'gemini-pro-agent','used_percent':0}]}})
        self.assertEqual(bar._icon_key, (100, 'antigravity'))

    def test_all_exhausted_stays_zero(self):
        bar = self.draw({'claude': {'windows':[{'label':'Weekly','used_percent':100}]},
                         'codex': {'windows':[{'label':'Weekly','used_percent':100}]}})
        self.assertEqual(bar._icon_key[0], 0)

    def test_unknown_quota_is_not_available(self):
        bar = self.draw({'gemini': {'status':'no_credentials'}, 'chatgpt': {'status':'unsupported'}})
        self.assertIsNone(bar._icon_key)
