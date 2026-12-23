"""What the macOS menu bar item shows, and when the floating widget comes back. No AppKit needed."""
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tracker import widget


class MenuBarTests(unittest.TestCase):
    def bar(self, limits=None, mode='menubar'):
        bar = widget.Widget.__new__(widget.Widget)
        bar.cfg = {'widget': {'mac_display': mode}, 'sources': {}}
        bar.show = ['claude', 'codex']
        bar.engine = SimpleNamespace(snapshot={'limits': limits or {}})
        bar.root = Mock()
        bar.root.state.return_value = 'normal'
        bar.tip = bar._tip_job = None
        return bar

    @staticmethod
    def window(label, used, minutes=300):
        return {'label': label, 'used_percent': used, 'window_minutes': minutes, 'resets_at': time.time() + 7230}

    def test_entries_show_the_tightest_window_and_turn_critical(self):
        limits = {'claude': {'status': 'ok', 'plan': 'Pro', 'windows': [self.window('5시간', 66), self.window('주간', 20, 10080)]},
                  'codex': {'status': 'offline', 'windows': [self.window('5시간', 99)]}}
        entries, sections, actions, summary = self.bar(limits)._menu_bar_data(limits)
        self.assertEqual([(round(a, 2), c, t) for a, c, t in entries],
                         [(.34, widget.C['claude'], '34%'), (.01, 'critical', '1%')])
        self.assertEqual([r['label'] for r in sections[0]['rows']], ['5시간', '주간'])
        self.assertEqual(sections[0]['rows'][0]['note'], '2시간 0분 후 초기화')
        self.assertEqual(len(sections[1]['notes']), 1)
        self.assertIn('Claude 34% 남음', summary)
        self.assertNotIn('signin', [key for key, _ in actions])

    def test_login_about_to_end_is_announced_with_a_sign_in_action(self):
        for days, soon in ((2, True), (4, False)):
            lim = {'status': 'ok', 'windows': [self.window('5시간', 50)], 'login_until': time.time() + days * 86400}
            entries, sections, actions, _ = self.bar()._menu_bar_data({'claude': lim})
            self.assertEqual(entries[0][2], '50%')
            self.assertEqual(any('로그인이' in n for n in sections[0]['notes']), soon)
            self.assertEqual(actions[0][0] == 'signin', soon)
        self.assertIsNone(widget.signin_ends('claude', {'status': 'relogin', 'login_until': time.time() + 60}))

    def test_sign_in_and_empty_states(self):
        limits = {'claude': {'status': 'relogin'}}
        entries, _, actions, _ = self.bar(limits)._menu_bar_data(limits)
        self.assertEqual(entries[0][2], '로그인')
        self.assertEqual(actions[0][0], 'signin')
        self.assertEqual(self.bar()._menu_bar_data({})[0][0][2], '—')

    def test_widget_returns_while_the_menu_bar_has_no_place(self):
        bar = self.bar()
        bar._menu_bar = Mock()
        bar._show_widget(False)
        bar.root.withdraw.assert_called_once()
        bar.root.state.return_value = 'withdrawn'
        with patch.object(widget.updater, 'log'):
            bar._menu_bar.placed.return_value = False
            bar._check_menu_bar()
            self.assertFalse(bar._hidden)
            bar.root.deiconify.assert_called_once()
            bar._menu_bar.placed.return_value = True
            bar._check_menu_bar()
        self.assertTrue(bar._hidden)

    def test_without_pyobjc_the_widget_stays(self):
        bar = self.bar()
        with patch.dict('sys.modules', {'tracker.mac_menu': None}), patch.object(widget.updater, 'log'):
            bar._mac_display('menubar')
        self.assertIsNone(bar._menu_bar)
        self.assertFalse(bar._hidden)
        bar.root.withdraw.assert_not_called()

    def test_quit_click_stops_the_loop(self):
        bar = self.bar()
        bar._menu_bar = SimpleNamespace(clicks=deque(['refresh', 'quit', 'dashboard']))
        with patch.object(bar, 'refresh') as refresh, patch.object(bar, 'quit') as quit_:
            bar._menu_clicks()
        refresh.assert_called_once()
        quit_.assert_called_once()
        bar.root.after.assert_not_called()


if __name__ == '__main__':
    unittest.main()
