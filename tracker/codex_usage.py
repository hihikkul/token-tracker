"""Dashboard-only Codex usage, separate from records and ranking."""
import ctypes
import json
import os
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import date
from pathlib import Path

from . import paths, pricing, stats, updater

KEY = 'codex_account_usage'
INTERVAL = 6 * 3600
DEADLINE = 40
GRACE = 5
MAX_LINE = 4 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024


def work_sessions():
    uri = (paths.codex_root() / 'state_5.sqlite').absolute().as_uri()
    try:
        with closing(sqlite3.connect(uri + '?mode=ro', uri=True, timeout=.1)) as conn:
            return {row[0] for row in conn.execute(
                'SELECT id FROM threads WHERE originator = ?', ('codex_work_desktop',))}
    except sqlite3.Error:
        return None


def local_split(db, now):
    sessions = work_sessions()
    if sessions is None:
        return None
    out = {kind: {period: {'tokens': 0, 'cost': 0.0} for period in ('last7', 'last30')}
           for kind in ('codex', 'work')}
    rows = db.query(f"SELECT session, model, {pricing.PEAK_SQL} AS peak, ts>=? AS recent, "
                    f"{stats._sum_sql()} FROM records WHERE source='codex' AND uid LIKE 'x:%' "
                    'AND ts>=? AND ts<=? GROUP BY session, model, peak, recent',
                    (now - 7 * 86400, now - 30 * 86400, now))
    for row in rows:
        split = out['work' if row['session'] in sessions else 'codex']
        tokens, cost = stats._total(row), stats._cost(row)
        for period in ('last30', 'last7') if row['recent'] else ('last30',):
            split[period]['tokens'] += tokens
            split[period]['cost'] += cost
    return out


def _executable():
    cwd = Path.cwd().resolve()
    app_roots = {paths.APP_DIR.resolve(), paths.APP_ROOT.resolve()}
    if getattr(sys, 'frozen', False):
        app_roots.add(Path(sys.executable).resolve().parent)

    def excluded(directory):
        return directory == cwd or any(root == directory or root in directory.parents for root in app_roots)
    search = os.get_exec_path()
    if sys.platform == 'darwin':
        search += ['/opt/homebrew/bin', '/usr/local/bin', str(paths.HOME / '.local/bin')]
    for entry in search:
        directory = Path(entry)
        if not directory.is_absolute() or excluded(directory.resolve()):
            continue
        for name in ('codex.exe', 'codex.cmd') if os.name == 'nt' else ('codex',):
            exe = shutil.which(str(directory / name))
            if exe and not excluded(Path(exe).resolve().parent):
                return exe
    return None


def _start(exe):
    argv = [exe, 'app-server']
    options = {'start_new_session': True}
    if os.name == 'nt':
        options = {'creationflags': subprocess.CREATE_NO_WINDOW}
        if Path(exe).suffix.lower() == '.cmd':
            shell = str(Path(os.environ['SystemRoot']) / 'System32' / 'cmd.exe')
            options.update(executable=shell, env=dict(os.environ, TOKENTRACKER_CODEX_EXE=exe))
            argv = f'"{shell}" /d /v:off /s /c ""%TOKENTRACKER_CODEX_EXE%" app-server"'
    return subprocess.Popen(argv, cwd=paths.data_dir(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0, **options)


def _lines(pipe, deadline, cancel):
    if os.name == 'nt':
        import msvcrt
        from ctypes import wintypes
        peek = ctypes.WinDLL('kernel32', use_last_error=True).PeekNamedPipe
        peek.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                         ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
        handle = msvcrt.get_osfhandle(pipe.fileno())
        available = wintypes.DWORD()
    pending = bytearray()
    total = 0
    while not cancel.is_set() and (remaining := deadline - time.monotonic()) > 0:
        delay = min(.05, remaining)
        if os.name == 'nt':
            if not peek(handle, None, 0, None, ctypes.byref(available), None):
                error = ctypes.get_last_error()
                if error == 109:  # broken pipe (EOF)
                    return
                raise ctypes.WinError(error)
            if not available.value:
                cancel.wait(delay)
                continue
            size = min(8192, available.value)
        else:
            if not select.select([pipe], [], [], delay)[0]:
                continue
            size = 8192
        chunk = os.read(pipe.fileno(), size)
        if not chunk:
            return
        total += len(chunk)
        if total > MAX_TOTAL:
            raise ValueError('output limit')
        parts = chunk.split(b'\n')
        for part in parts[:-1]:
            pending.extend(part)
            if len(pending) >= MAX_LINE:
                raise ValueError('line limit')
            yield pending
            pending = bytearray()
        pending.extend(parts[-1])
        if len(pending) > MAX_LINE:
            raise ValueError('line limit')
    if not cancel.is_set():
        raise TimeoutError


def _finish(proc, cancel):
    with proc.stdout:
        try:
            proc.stdin.close()
            until = time.monotonic() + GRACE
            while proc.poll() is None and (remaining := until - time.monotonic()) > 0:
                if cancel.wait(min(.05, remaining)):
                    break
            exit_code = proc.poll()
        finally:
            if os.name != 'nt':
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif proc.poll() is None:
                taskkill = Path(os.environ['SystemRoot']) / 'System32' / 'taskkill.exe'
                subprocess.run([str(taskkill), '/T', '/F', '/PID', str(proc.pid)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
            if proc.poll() is None:
                proc.kill()
            proc.wait()
    return exit_code


def _token_count(value):
    if type(value) is not int or value < 0:
        raise ValueError('invalid tokens')
    return value


def _usage(result):
    lifetime = result['summary']['lifetimeTokens']
    if lifetime is not None:
        _token_count(lifetime)
    buckets = result['dailyUsageBuckets']
    if buckets is not None and not isinstance(buckets, list):
        raise ValueError('invalid buckets')
    days = []
    for bucket in buckets or []:
        day = bucket['startDate']
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError('invalid date')
        days.append([day, _token_count(bucket['tokens'])])
    return {'fetched_at': time.time(), 'lifetime': lifetime, 'days': days}


def _exchange(proc, deadline, cancel):
    def send(message):
        proc.stdin.write(json.dumps(message).encode('utf-8') + b'\n')

    send({'id': 1, 'method': 'initialize', 'params': {'clientInfo': {
        'name': 'token-tracker', 'title': 'Token Tracker', 'version': updater.local_version()}}})
    expected = 1
    for line in _lines(proc.stdout, deadline, cancel):
        if cancel.is_set() or time.monotonic() >= deadline:
            break
        try:
            reply = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(reply, dict) or type(reply.get('id')) is not int or reply['id'] != expected:
            continue
        if 'error' in reply or 'result' not in reply:
            raise ValueError('request failed')
        if expected == 2:
            return _usage(reply['result'])
        send({'method': 'initialized'})
        send({'id': 2, 'method': 'account/usage/read'})
        expected = 2
    raise ValueError('no reply')


def fetch_account(db, cancel=None):
    cancel = cancel if cancel is not None else threading.Event()
    if cancel.is_set() or paths.load_config().get(KEY) is not True:
        return
    deadline = time.monotonic() + DEADLINE
    try:
        exe = _executable()
        if not exe:
            db.set_kv(KEY + '_error', '설치된 Codex를 찾지 못했어요.')
            return
        if cancel.is_set():
            return
        proc = _start(exe)
        try:
            value = _exchange(proc, deadline, cancel)
        finally:
            exit_code = _finish(proc, cancel)
        if exit_code not in (None, 0):
            raise ValueError('child failed')
    except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.SubprocessError):
        if not cancel.is_set():
            db.set_kv(KEY + '_error', 'Codex 계정 사용량을 가져오지 못했어요.')
    else:
        if not cancel.is_set():
            db.set_kv(KEY, value)
            db.set_kv(KEY + '_error', None)


def account_summary(db, enabled):
    account = {'enabled': enabled, 'fetched_at': None, 'error': None, 'lifetime': None,
               'last7': None, 'last30': None, 'last_day': None}
    if not enabled:
        return account
    value = db.get_kv(KEY) or {}
    account.update(fetched_at=value.get('fetched_at'), lifetime=value.get('lifetime'),
                   error=db.get_kv(KEY + '_error'))
    days = [(date.fromisoformat(day), tokens) for day, tokens in value.get('days', [])]
    if days:
        latest = max(day for day, _ in days)
        account.update(last_day=latest.isoformat(),
                       last7=sum(n for day, n in days if (latest - day).days < 7),
                       last30=sum(n for day, n in days if (latest - day).days < 30))
    return account
