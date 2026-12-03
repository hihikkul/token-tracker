import errno
import hashlib
import io
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, call, patch

from tracker import server, updater, widget


VERSION = '2.3.1'
APP = 'Token Tracker.app'
BUNDLE_ID = 'io.github.hihikkul.tokentracker'
URL = 'https://github.com/hihikkul/token-tracker/releases/download/v2.3.1/TokenTracker-2.3.1-mac-arm64.dmg'


def bundle(path, version, bundle_id=BUNDLE_ID, folder='Resources'):
    contents = path / 'Contents'
    (contents / folder).mkdir(parents=True, exist_ok=True)
    (contents / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': bundle_id}))
    (contents / folder / 'VERSION').write_text(version, encoding='utf-8')


class MacTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.target = self.data / APP
        self.mock(updater.paths, 'data_dir', return_value=self.data)
        self.mock(updater, 'log')

    def mock(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def test_bundle_detection_and_permissions(self):
        self.target.mkdir()
        exe = self.target / 'Contents' / 'MacOS' / 'Token Tracker'
        with patch.object(updater.sys, 'executable', str(exe)), patch.object(updater.sys, 'frozen', True, create=True):
            with patch.object(updater.sys, 'platform', 'win32'):
                self.assertIsNone(updater.mac_bundle())
            with patch.object(updater.sys, 'platform', 'darwin'):
                self.assertEqual(updater.mac_bundle(), self.target)
                for blocked in (self.target.parent, self.target, None):
                    with patch.object(os, 'access', side_effect=lambda p, mode: mode == os.W_OK and p != blocked):
                        self.assertEqual(updater.can_self_update(), blocked is None)
                with patch.object(updater.sys, 'frozen', False):
                    self.assertIsNone(updater.mac_bundle())

    def test_architecture_exact_name_digest_and_request(self):
        assets = [{'name': f'TokenTracker-{VERSION}-mac-{arch}.dmg', 'size': 23,
                   'browser_download_url': f'https://github.com/{arch}', 'digest': digest}
                  for arch, digest in [('x86_64', 'sha256:' + 'cd' * 32), ('arm64', 'sha256:' + 'Ab' * 32)]]
        for arch in ('arm64', 'x86_64'):
            response = io.BytesIO(json.dumps({'assets': assets}).encode())
            with patch.object(updater.platform, 'machine', return_value=arch), \
                    patch.object(updater.urllib.request, 'urlopen', return_value=response) as fetch:
                self.assertEqual(updater.mac_asset(VERSION),
                                 (f'https://github.com/{arch}', 23, 'ab' * 32 if arch == 'arm64' else 'cd' * 32))
            req = fetch.call_args.args[0]
            self.assertEqual(req.full_url, f'https://api.github.com/repos/{updater.REPO}/releases/tags/v{VERSION}')
            self.assertEqual(req.get_header('Accept'), 'application/vnd.github+json')
            self.assertTrue(req.get_header('User-agent'))
            self.assertEqual(fetch.call_args.kwargs['timeout'], 20)

    def test_missing_asset_or_release(self):
        for response in ({'return_value': io.BytesIO(b'{"assets":[{"name":"unrelated.dmg"}]}')},
                         {'side_effect': urllib.error.HTTPError(URL, 404, 'Not Found', {}, None)}):
            with patch.object(updater.urllib.request, 'urlopen', **response), \
                    self.assertRaisesRegex(RuntimeError, 'GitHub is still publishing this version'):
                updater.mac_asset(VERSION)

    def apply_setup(self):
        self.mock(updater, 'mac_bundle', return_value=self.target)
        self.mock(updater, 'can_self_update', return_value=True)
        return self.mock(updater, 'install_dmg')

    def test_bad_download_never_installs(self):
        install = self.apply_setup()
        assess = self.mock(subprocess, 'run')
        for size, digest, reason in [(4, None, 'size'), (2, None, 'size'), (3, '0' * 64, 'SHA-256'),
                                     (updater._MAX_DMG + 1, None, 'size')]:
            with self.subTest(size=size), patch.object(updater, 'mac_asset', return_value=(URL, size, digest)), \
                    patch.object(updater.urllib.request, 'urlopen', return_value=io.BytesIO(b'dmg')) as fetch, \
                    self.assertRaisesRegex(RuntimeError, reason):
                updater.mac_apply(VERSION)
            if size > updater._MAX_DMG:
                fetch.assert_not_called()
            self.assertEqual(list(self.data.iterdir()), [])
        assess.assert_not_called()
        install.assert_not_called()

    def test_asset_without_sha256_digest_is_refused(self):
        asset = {'name': f'TokenTracker-{VERSION}-mac-arm64.dmg', 'size': 23,
                 'browser_download_url': 'https://github.com/arm64', 'digest': None}
        with patch.object(updater.platform, 'machine', return_value='arm64'),                 patch.object(updater.urllib.request, 'urlopen',
                             return_value=io.BytesIO(json.dumps({'assets': [asset]}).encode())):
            with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
                updater.mac_asset(VERSION)

    def test_verified_download_handoff(self):
        install = self.apply_setup()
        self.mock(updater, 'mac_asset', return_value=(URL, 3, hashlib.sha256(b'dmg').hexdigest()))
        fetch = self.mock(updater.urllib.request, 'urlopen', side_effect=lambda *a, **kw: io.BytesIO(b'dmg'))
        progress = Mock()
        received = []
        install.side_effect = lambda dmg, app, expected: received.append((dmg.read_bytes(), app, expected))
        updater.mac_apply(VERSION, progress)
        self.assertEqual(received, [(b'dmg', self.target, VERSION)])
        progress.assert_called_once_with()
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(list(self.data.iterdir()), [])

    def test_detached_relaunch_keeps_port_out_of_shell_script(self):
        spawn = self.mock(subprocess, 'Popen')
        self.mock(updater, 'mac_bundle', return_value=self.target)
        updater.restart(9876)
        cmd = spawn.call_args.args[0]
        self.assertEqual(cmd[:2], ['/bin/sh', '-c'])
        self.assertEqual(cmd[3:], [str(self.target), '--args', '--wait-port', '--port', '9876'])
        self.assertTrue(spawn.call_args.kwargs['start_new_session'])


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.target, self.src, self.dmg = root / 'Applications' / APP, root / APP, root / 'release.dmg'
        bundle(self.target, '0.0.1')
        bundle(self.src, VERSION)
        self.old = self.target.with_name(f'.{APP}.old')
        self.new = self.target.with_name(f'.{APP}.new')
        self.commands = []
        self.log = patch.object(updater, 'log')
        self.log.start()
        self.addCleanup(self.log.stop)
        self.run = patch.object(subprocess, 'run', side_effect=self.command)
        self.run.start()
        self.addCleanup(self.run.stop)

    def command(self, args, **kwargs):
        cmd = Path(args[0]).name
        if cmd == 'hdiutil' and args[1] == 'attach':
            self.commands.append('attach')
            self.assertEqual(args[2:6], ['-nobrowse', '-readonly', '-noautoopen', '-mountpoint'])
            self.assertTrue(kwargs['check'])
            self.assertEqual(kwargs['timeout'], 120)
            self.mnt = Path(args[-2])
            shutil.copytree(self.src, self.mnt / APP)
        elif cmd == 'ditto':
            self.commands.append('ditto')
            self.assertEqual(Path(args[1]), self.mnt / APP)
            self.assertEqual(Path(args[2]), self.new)
            shutil.copytree(args[1], args[2], dirs_exist_ok=True)
        elif cmd == 'hdiutil' and args[1] == 'detach':
            self.commands.append('detach')
            self.assertEqual(args[2:], [str(self.mnt), '-force'])
            shutil.rmtree(self.mnt)
        else:
            self.fail(f'unexpected command: {args}')

    def install(self):
        updater.install_dmg(self.dmg, self.target, VERSION)

    def check_clean(self, version, folder='Resources'):
        self.assertEqual((self.target / 'Contents' / folder / 'VERSION').read_text(), version)
        self.assertFalse(self.old.exists())
        self.assertFalse(self.new.exists())
        self.assertEqual(self.commands[-1], 'detach')

    def test_swap_for_each_pyinstaller_layout(self):
        for folder in ('Resources', 'Frameworks', 'MacOS'):
            with self.subTest(folder=folder):
                shutil.rmtree(self.src)
                bundle(self.src, VERSION, folder=folder)
                self.install()
                self.assertTrue(self.old.is_dir())
                with patch.object(updater, 'mac_bundle', return_value=self.target):
                    updater.cleanup_mac()
                self.check_clean(VERSION, folder)
                self.assertEqual(self.commands[-3:], ['attach', 'ditto', 'detach'])

    def test_refuses_unrelated_target_even_with_right_name_or_identifier(self):
        bundle(self.target, '0.0.1', 'other.app')
        with self.assertRaisesRegex(RuntimeError, 'identifier'):
            self.install()
        wrong = self.target.with_suffix('.bak')
        bundle(wrong, VERSION)
        with self.assertRaisesRegex(RuntimeError, 'application bundle'):
            updater.install_dmg(self.dmg, wrong, VERSION)
        self.assertEqual(self.commands, [])

    def test_wrong_source_id_or_old_version_never_replaces_target(self):
        for version, ident, error in [(VERSION, 'other.app', 'identifier'), ('2.2.9', BUNDLE_ID, 'VERSION')]:
            bundle(self.src, version, ident)
            with self.assertRaisesRegex(RuntimeError, error):
                self.install()
            self.check_clean('0.0.1')
            self.assertNotIn('ditto', self.commands)

    def test_failed_copy_cleans_partial_new_and_leaves_old_app(self):
        def fail_copy(args, **kwargs):
            if Path(args[0]).name == 'ditto':
                (self.new / 'partial').touch()
                raise OSError('disk full')
            self.command(args, **kwargs)
        with patch.object(subprocess, 'run', side_effect=fail_copy), self.assertRaisesRegex(OSError, 'disk full'):
            self.install()
        self.check_clean('0.0.1')

    def test_failed_swap_restores_previous_bundle(self):
        rename = Path.rename
        def fail_new(path, dest):
            if path == self.new:
                self.assertTrue(self.old.exists())
                raise PermissionError('cannot replace')
            return rename(path, dest)
        with patch.object(updater.sys, 'platform', 'darwin'), patch.object(updater.ctypes, 'CDLL', return_value=object()), \
                patch.object(Path, 'rename', fail_new), self.assertRaisesRegex(PermissionError, 'replace'):
            self.install()
        self.check_clean('0.0.1')

    def test_partly_attached_image_is_detached_on_attach_error(self):
        def fail_attach(args, **kwargs):
            self.command(args, **kwargs)
            if args[1] == 'attach':
                raise subprocess.TimeoutExpired(args, 120)
        with patch.object(subprocess, 'run', side_effect=fail_attach), self.assertRaises(subprocess.TimeoutExpired):
            self.install()
        self.check_clean('0.0.1')

    def test_recovers_interrupted_copy_and_retains_backup_until_start(self):
        self.new.mkdir()
        (self.new / 'partial').touch()
        bundle(self.old, '0.0.0')
        self.install()
        version = Path('Contents/Resources/VERSION')
        self.assertEqual((self.old / version).read_text(), '0.0.1')
        self.assertFalse((self.target / 'partial').exists())
        with patch.object(updater, 'mac_bundle', return_value=None):
            updater.cleanup_mac()
        self.assertTrue(self.old.is_dir())
        with patch.object(updater, 'mac_bundle', return_value=self.target):
            updater.cleanup_mac()
        self.check_clean(VERSION)

    def test_refuses_unrecognized_backup_or_foreign_bundle(self):
        for path in (self.old, self.new):
            bundle(path, VERSION, 'unrelated.id')
            with self.assertRaises(RuntimeError):
                self.install()
            self.assertTrue((path / 'Contents/Info.plist').exists())
            shutil.rmtree(path)
        self.old.mkdir()
        (self.old / 'keep').touch()
        with self.assertRaises(RuntimeError):
            self.install()
        self.assertTrue((self.old / 'keep').exists())

    def test_leftover_symlinks_are_unlinked_not_followed(self):
        try:
            self.old.symlink_to(self.src, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f'directory symlinks unavailable: {exc}')
        self.new.symlink_to(self.src, target_is_directory=True)
        self.install()
        self.assertTrue((self.src / 'Contents/Info.plist').is_file())
        self.assertFalse(self.old.is_symlink())

    def test_atomic_exchange_leaves_previous_bundle_in_backup(self):
        def exchange(src, dst, flags):
            self.assertEqual((src, dst, flags), (os.fsencode(self.new), os.fsencode(self.target), 2))
            temp = self.target.with_name('exchange')
            self.target.rename(temp)
            self.new.rename(self.target)
            temp.rename(self.new)
            return 0
        libc = Mock()
        libc.renamex_np.side_effect = exchange
        with patch.object(updater.sys, 'platform', 'darwin'), patch.object(updater.ctypes, 'CDLL', return_value=libc):
            self.install()
        libc.renamex_np.assert_called_once()
        self.assertEqual((self.old / 'Contents/Resources/VERSION').read_text(), '0.0.1')
        self.assertEqual((self.target / 'Contents/Resources/VERSION').read_text(), VERSION)
        self.assertFalse(self.new.exists())

    def test_swap_errors_fall_back_only_when_unsupported(self):
        for err in (errno.EACCES, errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
            libc = Mock()
            libc.renamex_np.return_value = -1
            with self.subTest(err=err), patch.object(updater.sys, 'platform', 'darwin'), \
                    patch.object(updater.ctypes, 'CDLL', return_value=libc), patch.object(updater.ctypes, 'get_errno', return_value=err):
                if err == errno.EACCES:
                    with self.assertRaises(PermissionError):
                        self.install()
                    self.check_clean('0.0.1')
                else:
                    self.install()
                    self.assertTrue(self.old.is_dir())
                libc.renamex_np.assert_called_once_with(os.fsencode(self.new), os.fsencode(self.target), 0x2)


class UiTests(unittest.TestCase):
    def setUp(self):
        self.bar = widget.Widget.__new__(widget.Widget)
        self.bar.cfg = {'auto_update': False}
        self.bar.root, self.bar.menu, self.bar._note, self.bar._restart = Mock(), Mock(), Mock(), Mock()
        self.bar.root.after.side_effect = lambda ms, fn: fn()
        for p in (patch.object(widget.threading, 'Thread', side_effect=lambda *, target, daemon: Mock(start=target)),
                  patch.object(updater, 'is_frozen', return_value=True), patch.object(updater, 'log'),
                  patch.object(updater, 'check', return_value=VERSION)):
            p.start()
            self.addCleanup(p.stop)

    def test_writable_manual_install_and_disabled_automatic_check(self):
        with patch.object(updater, 'can_self_update', return_value=True), \
                patch.object(updater, 'mac_apply', side_effect=lambda new, on_install: on_install()) as apply:
            self.bar._update(manual=False)
            apply.assert_not_called()
            self.bar._update(manual=True)
            self.bar._restart.assert_called_once_with()
            self.assertEqual(self.bar._note.call_args_list,
                             [call('Checking…', 0), call(f'Downloading v{VERSION}…', 0), call('Installing…', 0)])
            self.bar.menu.insert_command.assert_not_called()

    def test_read_only_and_install_failure_both_offer_working_link(self):
        for writable in (False, True):
            self.bar._offered = None
            self.bar.menu.reset_mock()
            with patch.object(updater, 'can_self_update', return_value=writable), \
                    patch.object(updater, 'mac_apply', side_effect=RuntimeError('bad digest')) as apply:
                self.bar._update(manual=True)
            self.assertEqual(apply.called, writable)
            self.assertEqual('bad digest' in self.bar._note.call_args.args[0], writable)
            self.bar._restart.assert_not_called()
            item = self.bar.menu.insert_command.call_args.kwargs
            self.assertEqual(item['label'], f'Download v{VERSION}')
            with patch.object(widget.webbrowser, 'open') as browser:
                item['command']()
                browser.assert_called_once_with(widget.RELEASES)

    def test_dashboard_mode_and_callback(self):
        for writable, mode in [(True, 'install'), (False, 'download')]:
            engine = Mock()
            handler = server.make_handler(engine)
            req = Mock(path='/api/update', headers={})
            req._body.return_value = {}
            with patch.object(updater, 'can_self_update', return_value=writable):
                handler.do_POST(req)
            self.assertEqual(req._send.call_args.args[1]['mode'], mode)
            self.assertEqual(engine.update_callback.call_args_list, [call(VERSION)] if writable else [])
