"""Self-update from the GitHub repository.

The widget checks the VERSION file on GitHub a little after start and then every few hours.
When it is newer, the repository zip is downloaded, checked, and copied over this folder
(your records and settings live elsewhere, in %LOCALAPPDATA%\\TokenTracker), then the app
restarts itself. A folder cloned with git is updated with `git pull --ff-only` instead, so
git keeps tracking it; without git installed the update is refused.
"""
import ctypes
import errno
import hashlib
import io
import json
import os
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import paths

REPO = "hihikkul/token-tracker"
VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/main/VERSION"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/heads/main"
UA = {"User-Agent": "token-tracker-updater"}


def log(msg):
    """Timestamped trace of each update step in <data>/update.log (kept short)."""
    import time
    try:
        f = paths.data_dir() / "update.log"
        lines = f.read_text(encoding="utf-8").splitlines()[-200:] if f.exists() else []
        lines.append(time.strftime("%m-%d %H:%M:%S ") + msg)
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def local_version():
    try:
        return ((_root() or paths.APP_ROOT) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def _tuple(v):
    out = []
    for part in v.strip().lstrip("v").split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out)


def _root():
    """The folder that holds the app's source. A Windows exe built next to the source (for the
    taskbar) updates that folder and hands over to it; a packaged app on its own has none."""
    if getattr(sys, "frozen", False):
        beside = Path(sys.executable).resolve().parent
        return beside if (beside / "app.py").exists() else None
    return paths.APP_ROOT


def is_frozen():
    """A standalone packaged app, rather than an updatable source checkout."""
    return _root() is None


_MAC_ID = 'io.github.hihikkul.tokentracker'
_MAX_DMG = 300 * 1024 * 1024
_PUBLISHING = 'GitHub is still publishing this version, try again in a few minutes'


def mac_bundle():
    if sys.platform == 'darwin' and getattr(sys, 'frozen', False):
        return next((p for p in Path(sys.executable).parents if p.name.endswith('.app')), None)
    return None


def can_self_update():
    app = mac_bundle()
    return (app is not None and app.is_dir() and not app.is_symlink()
            and os.access(app.parent, os.W_OK) and os.access(app, os.W_OK))


def mac_asset(version):
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', version):
        raise ValueError('Invalid release version')
    arch = 'arm64' if platform.machine() == 'arm64' else 'x86_64'
    name = f'TokenTracker-{version}-mac-{arch}.dmg'
    req = urllib.request.Request(f'https://api.github.com/repos/{REPO}/releases/tags/v{version}',
                                 headers={**UA, 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            release = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            exc.close()
            raise RuntimeError(_PUBLISHING) from exc
        raise
    for asset in release.get('assets', []):
        if asset['name'] == name:
            # The download is trusted only through GitHub's own SHA-256 record of this asset.
            digest = asset.get('digest')
            if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9A-Fa-f]{64}', digest):
                raise RuntimeError('Release asset has no SHA-256 digest')
            return asset['browser_download_url'], asset['size'], digest[7:].lower()
    raise RuntimeError(_PUBLISHING)


def mac_apply(expected, on_install=None):
    target = mac_bundle()
    if target is None or not can_self_update():
        raise RuntimeError('App is not writable')
    log(f'looking up macOS release v{expected}')
    url, size, digest = mac_asset(expected)
    if type(size) is not int or not 0 < size <= _MAX_DMG:
        raise RuntimeError('Invalid DMG size (maximum 300 MB)')
    with tempfile.TemporaryDirectory(dir=paths.data_dir()) as tmp:
        dmg = Path(tmp) / 'update.dmg'
        sha = hashlib.sha256()
        received = 0
        log(f'downloading {size} bytes')
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=60) as src, dmg.open('xb') as out:
            while chunk := src.read(1024 * 1024):
                received += len(chunk)
                if received > size:
                    raise RuntimeError('DMG size mismatch')
                out.write(chunk)
                sha.update(chunk)
        if received != size:
            raise RuntimeError('DMG size mismatch')
        if sha.hexdigest() != digest:
            raise RuntimeError('DMG SHA-256 mismatch')
        # The DMGs are not Apple-signed, so a Gatekeeper assessment would always refuse them.
        # Instead the image must match GitHub's SHA-256 for this release asset (fetched over
        # verified HTTPS), and install_dmg checks the bundle id and version before swapping.
        if on_install:
            on_install()
        install_dmg(dmg, target, expected)


def _check_bundle(app):
    if app.is_symlink() or not app.is_dir() or not app.name.endswith('.app'):
        raise RuntimeError('Expected an application bundle (.app)')
    with (app / 'Contents' / 'Info.plist').open('rb') as f:
        if plistlib.load(f).get('CFBundleIdentifier') != _MAC_ID:
            raise RuntimeError('Unexpected bundle identifier')


def _clear_mac_leftover(target, suffix):
    path = target.with_name(f'.{target.name}.{suffix}')
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        contents = path / 'Contents'
        plist = contents / 'Info.plist'
        if not path.is_dir() or contents.is_symlink():
            raise RuntimeError(f'Unexpected update leftover: {path.name}')
        try:
            mode = plist.lstat().st_mode
        except FileNotFoundError:
            if suffix != 'new' and any(path.iterdir()):
                raise RuntimeError(f'Unrecognized backup: {path.name}')
        else:
            if not stat.S_ISREG(mode):
                raise RuntimeError(f'Expected Info.plist file: {path.name}')
            with plist.open('rb') as f:
                if plistlib.load(f).get('CFBundleIdentifier') != _MAC_ID:
                    raise RuntimeError(f'Unexpected bundle identifier: {path.name}')
        shutil.rmtree(path)
    return path


def cleanup_mac():
    target = mac_bundle()
    if target is not None:
        _clear_mac_leftover(target, 'old')


def install_dmg(dmg, target_app, expected):
    """Replace only our installed bundle from an already trusted disk image."""
    target = Path(target_app)
    _check_bundle(target)
    new = _clear_mac_leftover(target, 'new')
    old = _clear_mac_leftover(target, 'old')
    # Do not recursively clean a mount point: detach can fail or time out.
    tmp = Path(tempfile.mkdtemp())
    mnt = tmp / 'mnt'
    try:
        log('attaching read-only DMG')
        subprocess.run(['/usr/bin/hdiutil', 'attach', '-nobrowse', '-readonly', '-noautoopen',
                        '-mountpoint', str(mnt), str(dmg)], check=True, timeout=120)
        src = mnt / 'Token Tracker.app'
        log('checking bundle identity and version')
        _check_bundle(src)
        for folder in ('Resources', 'Frameworks', 'MacOS'):
            version = src / 'Contents' / folder / 'VERSION'
            if version.is_file():
                value = version.read_text(encoding='utf-8').strip()
                if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', value) or _tuple(value) < _tuple(expected):
                    raise RuntimeError('Wrong bundle VERSION: ' + value)
                break
        else:
            raise RuntimeError('Missing bundle VERSION')

        new.mkdir(mode=0o700)  # reserve the sibling; never reuse a partial or a symlink
        try:
            log('copying app with ditto')
            subprocess.run(['/usr/bin/ditto', str(src), str(new)], check=True, timeout=120)
            swap = (getattr(ctypes.CDLL(None, use_errno=True), 'renamex_np', None)
                    if sys.platform == 'darwin' else None)
            if swap is not None:
                swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
                if swap(os.fsencode(new), os.fsencode(target), 0x2) == 0:  # RENAME_SWAP
                    log('installed app with atomic swap')
                else:
                    err = ctypes.get_errno()
                    if err not in (errno.ENOTSUP, errno.EINVAL, errno.ENOSYS):
                        raise OSError(err, os.strerror(err))
                    swap = None
            if swap is None:
                log('installing app with two renames')
                target.rename(old)
                try:
                    new.rename(target)
                except BaseException:
                    log('restoring previous app')
                    old.rename(target)
                    raise
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            raise
        if swap is not None:
            new.rename(old)
    finally:
        log('detaching DMG')
        try:
            subprocess.run(['/usr/bin/hdiutil', 'detach', str(mnt), '-force'], check=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            log(f'could not detach DMG: {exc}')
        try:
            if mnt.exists():
                mnt.rmdir()
            tmp.rmdir()
        except OSError as exc:
            log(f'could not remove mount point: {exc}')


def mac_relaunch(app, port=None):
    command = ['/bin/sh', '-c', 'sleep 1; exec /usr/bin/open -n "$0" "$@"', str(app)]
    if port is not None:
        command.extend(['--args', '--wait-port', '--port', str(port)])
    subprocess.Popen(command, start_new_session=True, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def is_git_checkout():
    return bool(_root()) and (_root() / ".git").exists()


def check():
    """Newer version string on GitHub, or None."""
    req = urllib.request.Request(VERSION_URL, headers=UA)
    with urllib.request.urlopen(req, timeout=10) as r:
        remote = r.read().decode("utf-8").strip()
    return remote if _tuple(remote) > _tuple(local_version()) else None


def apply(expected):
    """Download the repository and copy it over this folder. Raises on any problem."""
    req = urllib.request.Request(ZIP_URL, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = zf.namelist()
    top = names[0].split("/")[0] + "/"
    need = {top + "app.py", top + "VERSION", top + "tracker/engine.py"}
    if not need.issubset(names):
        raise RuntimeError("downloaded files are not token-tracker")
    # raw.githubusercontent.com can lag the zip by a few minutes; anything at least as new is fine
    got = zf.read(top + "VERSION").decode("utf-8").strip()
    if _tuple(got) < _tuple(expected):
        raise RuntimeError("GitHub is still publishing this version, try again in a few minutes")
    with tempfile.TemporaryDirectory(dir=paths.data_dir()) as tmp:
        new = Path(tmp) / "new"
        for n in names:
            rel = n[len(top):]
            if not rel or n.endswith("/") or ".." in rel.split("/"):
                continue
            dst = new.joinpath(*rel.split("/"))
            dst.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(n) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
        # everything is unpacked; now swap files in one quick pass
        _swap_in(new, _root(), Path(tmp) / "backup")


_LAUNCHER = 'TokenTracker.exe'


def cleanup_launcher(root):
    try:
        (root / (_LAUNCHER + '.old')).unlink()
    except OSError:
        pass


def _replace_file(src, dst):
    """Put a copy of src at dst in one step. Returns where a running exe was renamed aside
    (it can't be overwritten on Windows, but it can be renamed), else None."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    try:
        shutil.copy2(src, part)
        try:
            os.replace(part, dst)
            return None
        except PermissionError:
            if dst.name != _LAUNCHER:
                raise
            aside = dst.with_name(dst.name + ".old")
            try:
                aside.unlink()
            except OSError:
                pass
            os.replace(dst, aside)
            try:
                os.replace(part, dst)
            except OSError:
                os.replace(aside, dst)
                raise
            return aside
    finally:
        try:
            part.unlink()
        except OSError:
            pass


def _swap_in(new, root, backup):
    """Copy every file under new over root, all or nothing.

    Each file it replaces is backed up first; if any copy fails, the files already swapped are
    put back and the error is raised, so a half-updated folder never runs. VERSION goes last:
    as long as it still says the old version, the update is offered (and tried) again."""
    files = sorted((p.relative_to(new) for p in new.rglob("*") if p.is_file()),
                   key=lambda rel: rel.as_posix() == "VERSION")
    done = []  # (installed file, its backup or None when it is new, exe renamed aside or None)
    try:
        for rel in files:
            dst = root / rel
            saved = None
            if dst.exists():
                saved = backup / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, saved)
            done.append((dst, saved, None))
            done[-1] = (dst, saved, _replace_file(new / rel, dst))
    except BaseException:
        for dst, saved, aside in reversed(done):
            try:
                if aside is not None:
                    os.replace(aside, dst)  # the original exe, renamed aside while it ran
                elif saved is not None:
                    _replace_file(saved, dst)
                elif dst.exists():
                    dst.unlink()
            except OSError as e:
                log(f"rollback could not restore {dst}: {e}")
        raise


def _git(*args):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    r = subprocess.run(["git", "-C", str(_root()), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, creationflags=flags)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                           else f"git {args[0]} failed")
    return r.stdout


def install(expected):
    """Bring this folder to the newest version, the way that fits how it was installed."""
    if is_git_checkout():
        if not shutil.which("git"):
            raise RuntimeError("git is not installed; update with git pull")
        if _git("status", "--porcelain", "--untracked-files=no").strip():
            raise RuntimeError("local file changes; commit or discard them first")
        _git("pull", "--ff-only", "origin", "main")
        if _tuple(local_version()) < _tuple(expected):
            raise RuntimeError("pulled, but the version did not change")
        return
    apply(expected)


def _python():
    exe = sys.executable
    if getattr(sys, "frozen", False):
        exe = shutil.which("pythonw") or shutil.which("python") or ""
        if not exe:
            raise OSError("Python not found")
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return w if os.name == "nt" and os.path.exists(w) else exe


def restart(port):
    """Start a fresh copy that waits for this one to close, then let the caller exit."""
    bundle = mac_bundle()
    if bundle is not None:
        return mac_relaunch(bundle, port)
    exe = _python()  # from an exe, continue with Python: the exe still holds the old code
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe, str(_root() / "app.py"), "--wait-port", "--port", str(port)], cwd=str(_root()),
                     creationflags=flags, close_fds=True)
