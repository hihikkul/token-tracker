"""Exercise the real Tk/Windows lifecycle; mocks cannot detect wrapper replacement."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tracker import widget


@unittest.skipUnless(os.name == 'nt', 'Windows taskbar lifecycle')
class WindowsMinimize(unittest.TestCase):
    def test_repeated_minimize_restores_same_window_and_icon(self):
        import ctypes
        from ctypes import wintypes

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        data = Path(temp.name)
        for target, value in (('data_dir', data), ('config_path', data / 'config.json')):
            isolated = patch.object(widget.paths, target, return_value=value)
            isolated.start()
            self.addCleanup(isolated.stop)
        quiet = patch.object(widget.updater, 'log')
        quiet.start()
        self.addCleanup(quiet.stop)

        class Engine:
            snapshot = {'limits': {'claude': {'windows': [
                {'label': '주간', 'used_percent': 100}]}}, 'updated': 1}

        cfg = {'auto_update': False, 'widget': {'taskbar': True},
               'sources': {key: key == 'claude' for key in widget.sources.names()}}
        config = patch.object(widget.paths, 'load_config', return_value=cfg)
        config.start()
        self.addCleanup(config.stop)
        bar = widget.Widget(Engine(), 'http://127.0.0.1:8765')
        self.addCleanup(bar.root.destroy)
        user = ctypes.windll.user32
        user.IsIconic.argtypes = [wintypes.HWND]
        user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        def wait_for(condition):
            deadline = time.monotonic() + 5
            while True:
                bar.root.update()
                if condition():
                    return
                self.assertLess(time.monotonic(), deadline, 'window condition timed out')
                time.sleep(.01)

        wait_for(lambda: bar.bar.winfo_ismapped() and getattr(bar.root, '_native_icons', None))
        original = widget.Win.hwnd(bar.root)
        for _ in range(3):
            bar.minimize()
            wait_for(lambda: user.IsIconic(original) and not bar.bar.winfo_ismapped())
            self.assertEqual(widget.Win.hwnd(bar.root), original)
            rect = wintypes.RECT()
            user.GetWindowRect(original, ctypes.byref(rect))
            self.assertLess(rect.left, -10000)  # no empty strip on the desktop
            self.assertTrue(user.SendMessageW(original, 0x7f, 1, 0))  # WM_GETICON
            user.ShowWindow(original, 9)  # taskbar restore uses SW_RESTORE
            wait_for(lambda: not user.IsIconic(original) and bar.bar.winfo_ismapped()
                     and bar.root.overrideredirect() and user.SendMessageW(original, 0x7f, 1, 0))
            self.assertEqual(widget.Win.hwnd(bar.root), original)
