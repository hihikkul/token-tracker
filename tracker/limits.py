"""Remaining plan limits.

Claude : GET https://api.anthropic.com/api/oauth/usage with the OAuth token Claude Code
         stored at login (~/.claude/.credentials.json). Undocumented endpoint, rate
         limited per token -> polled at most every few minutes, last good value cached.
         When the stored token has expired (common when Claude Code runs only inside the
         desktop app, which keeps its own login), it is refreshed the same way Claude Code
         does it and the new pair is written back to the same place (that file, or the macOS
         Keychain item), other fields untouched.
Codex  : read from the rate_limits block Codex writes into its session logs (no network),
         kept per account because one PC can be signed into several.
Gemini : no usage-limit source available.
"""
import json
import math
import os
import time
import urllib.error
import urllib.request

from . import paths, tls
from .collectors import parse_ts, same_quota

CLAUDE_URL = "https://api.anthropic.com/api/oauth/usage"
DEEPSEEK_URL = "https://api.deepseek.com/user/balance"
CLAUDE_OPEN = "Open Claude Code once to renew the sign-in"
# Claude Code's public OAuth client (same values the Claude Code CLI uses to refresh its login)
CLAUDE_TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLAUDE_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
REFRESH_RETRY_SEC = 1800
# Claude Code's refresh token lasts about 30 days and is replaced on every refresh. A refresh in
# its last week may move that end forward, but the server can also keep the original date, so it
# is tried once a day and not on every round.
KEEPALIVE_SEC = 7 * 86400
KEEPALIVE_RETRY_SEC = 86400


# `cred_file` below is the credentials file or, on a Mac, paths.ClaudeKeychain
def _read_raw(cred_file):
    if isinstance(cred_file, paths.ClaudeKeychain):
        return cred_file.read() or {}
    return json.loads(cred_file.read_text(encoding="utf-8"))


def _read_oauth(cred_file):
    try:
        return _read_raw(cred_file).get("claudeAiOauth") or {}
    except (OSError, ValueError):
        return {}


_OAUTH_FIELDS = ("accessToken", "refreshToken", "expiresAt", "refreshTokenExpiresAt", "scopes")
# A renewed login that could not be written to the credentials file (locked, disk full...).
# The old refresh token is already spent by then, so the new pair is kept here and saved on a
# later round; reading the file again would hand back the spent token and end the sign-in.
# Memory only: a second copy of the secret on disk is avoided on purpose.
_pending = {}  # str(credentials file) -> {"base": refresh token the file holds, "oauth": fields}


def _current_oauth(cred_file):
    """(login to use, refresh token in the file): the file's login, or a renewed one that is
    still waiting to be written over it."""
    oauth = _read_oauth(cred_file)
    pending = _pending.get(str(cred_file))
    if pending:
        if oauth.get("refreshToken") == pending["base"]:
            return {**oauth, **pending["oauth"]}, pending["base"]
        _pending.pop(str(cred_file), None)  # Claude Code saved a newer login meanwhile
    return oauth, oauth.get("refreshToken")


def _save_oauth(cred_file, fields, base):
    """Write renewed login fields into the credentials file as it is right now.

    The file is read again just before writing, so whatever Claude Code changed while the
    refresh was in flight (MCP logins, other settings) is kept. Returns "saved", "superseded"
    (Claude Code renewed the login itself meanwhile, and its file wins) or "failed"."""
    try:
        raw = _read_raw(cred_file)
        if not isinstance(raw, dict):
            raise ValueError("not a JSON object")
    except (OSError, ValueError):
        return "failed"
    current = raw.get("claudeAiOauth") or {}
    if current.get("refreshToken") != base:
        return "superseded"
    raw["claudeAiOauth"] = {**current, **fields}
    if isinstance(cred_file, paths.ClaudeKeychain):
        return "saved" if cred_file.write(raw) else "failed"
    tmp = cred_file.with_name(cred_file.name + ".tokentracker.tmp")
    try:
        try:
            mode = (os.stat(cred_file).st_mode & 0o777) | 0o200  # same owner-only mode as the file
        except OSError:
            mode = 0o600
        try:
            tmp.unlink()
        except OSError:
            pass
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w", encoding="utf-8") as f:
            f.write(json.dumps(raw))
        for attempt in range(5):
            try:
                os.replace(tmp, cred_file)
                return "saved"
            except PermissionError:  # Windows: Claude Code has the file open this instant
                if attempt == 4:
                    raise
                time.sleep(0.2)
    except OSError:
        return "failed"
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _flush_pending(cred_file):
    """Retry writing a renewed login that an earlier round could not save."""
    pending = _pending.get(str(cred_file))
    if pending and _save_oauth(cred_file, pending["oauth"], pending["base"]) != "failed":
        _pending.pop(str(cred_file), None)


def _refresh_claude(cred_file, db):
    """Refresh an expired Claude Code login and write it back. Returns (oauth, error)."""
    now = time.time()
    if now - (db.get_kv("claude_refresh_failed_at") or 0) < REFRESH_RETRY_SEC:
        return None, "recent_failure"
    key = str(cred_file)
    oauth, base = _current_oauth(cred_file)
    rt = oauth.get("refreshToken")
    if not rt:
        return None, "no_refresh_token"
    body = {"grant_type": "refresh_token", "refresh_token": rt, "client_id": CLAUDE_CLIENT_ID}
    if oauth.get("scopes"):
        body["scope"] = " ".join(oauth["scopes"])
    req = urllib.request.Request(CLAUDE_TOKEN_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "tokentracker/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # Claude Code may have refreshed (and so replaced the refresh token) at the same moment
        fresh = _read_oauth(cred_file)
        if fresh.get("refreshToken") and fresh.get("refreshToken") not in (rt, base):
            _pending.pop(key, None)
            return fresh, None
        db.set_kv("claude_refresh_failed_at", now)
        return None, ("relogin" if e.code in (400, 401, 403) else f"http_{e.code}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, "offline"
    if not data.get("access_token"):
        db.set_kv("claude_refresh_failed_at", now)
        return None, "bad_response"
    oauth["accessToken"] = data["access_token"]
    oauth["refreshToken"] = data.get("refresh_token") or rt
    if data.get("expires_in"):
        oauth["expiresAt"] = int((now + float(data["expires_in"])) * 1000)
    # Claude Code treats the login as gone once refreshTokenExpiresAt has passed, so it must
    # move forward together with the new refresh token (same fields Claude Code writes)
    if data.get("refresh_token_expires_in"):
        oauth["refreshTokenExpiresAt"] = int((now + float(data["refresh_token_expires_in"])) * 1000)
    elif data.get("refresh_token") and data["refresh_token"] != rt:
        oauth["refreshTokenExpiresAt"] = int((now + 30 * 86400) * 1000)
    if isinstance(data.get("scope"), str) and data["scope"].strip():
        oauth["scopes"] = data["scope"].split()
    fields = {k: oauth[k] for k in _OAUTH_FIELDS if k in oauth}
    saved = _save_oauth(cred_file, fields, base)
    if saved == "superseded":
        _pending.pop(key, None)
        fresh = _read_oauth(cred_file)
        return (fresh, None) if fresh.get("accessToken") else (oauth, None)
    if saved == "failed":
        # the new refresh token must not be lost, or Claude Code would need a new login
        _pending[key] = {"base": base, "oauth": fields}
        return oauth, "not_saved"
    _pending.pop(key, None)
    db.set_kv("claude_refresh_failed_at", 0)
    return oauth, None

CLAUDE_LABELS = {
    "five_hour": ("5h", 1),
    "seven_day": ("Weekly", 2),
    "seven_day_opus": ("Weekly Opus", 3),
    "seven_day_sonnet": ("Weekly Sonnet", 4),
    "seven_day_oauth_apps": ("Weekly Apps", 5),
}


def _claude_window(key):
    return key in ('five_hour', 'seven_day') or (key or '').startswith('seven_day_')


def _window_label(minutes):
    if not minutes:
        return "Limit"
    m = int(minutes)
    if 280 <= m <= 320:
        return "5h"
    if 9900 <= m <= 10200:
        return "Weekly"
    if m % 1440 == 0:
        return f"{m // 1440}d"
    return f"{round(m / 60)}h"


class _Relogin(Exception):
    pass


def _get_usage(token):
    req = urllib.request.Request(CLAUDE_URL, headers={
        "Authorization": f"Bearer {token}",
        "anthropic-beta": "oauth-2025-04-20",
        "Accept": "application/json",
        "User-Agent": "tokentracker-personal/1.0",
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_claude(db, force=False):
    cfg = paths.load_config()
    cached = db.get_kv("claude_limits") or {}
    if cached.get('windows'):  # cached responses from before extra_usage was separated
        cached['windows'] = [w for w in cached['windows'] if _claude_window(w.get('key'))]
    now = time.time()
    min_gap = cfg.get("limits_interval_sec", 300)
    if cached.get("backoff_until", 0) > now and not force:
        return cached
    if not force and now - cached.get("checked_at", 0) < min_gap:
        return cached

    result = {"source": "claude", "checked_at": now, "windows": cached.get("windows", []),
              "fetched_at": cached.get("fetched_at"), "status": "ok", "message": ""}
    cred_file = paths.claude_credentials_file()
    stored = None
    if not cred_file:
        try:
            keychain = paths.claude_keychain()
            stored = keychain.read() if keychain else None
        except (OSError, ValueError):  # locked or busy, e.g. right after waking up
            result.update(status="offline", message="Couldn't read the macOS keychain. Retrying shortly")
            db.set_kv("claude_limits", result)
            return result
        cred_file = keychain if stored and stored.get("claudeAiOauth") else None
    if not cred_file:
        result.update(status="no_credentials",
                      message="Claude Code login credentials were not found")
        db.set_kv("claude_limits", result)
        return result
    _flush_pending(cred_file)
    oauth = _current_oauth(cred_file)[0]
    token = oauth.get("accessToken")
    sub = (oauth.get("subscriptionType") or "").lower()
    if sub:
        result["plan"] = {"max": "Max", "pro": "Pro", "team": "Team", "enterprise": "Enterprise",
                          "free": "Free"}.get(sub, sub.title())
        tier = str(oauth.get("rateLimitTier") or "")
        if "20x" in tier:
            result["plan"] += " 20x"
        elif "5x" in tier:
            result["plan"] += " 5x"
    exp = oauth.get("expiresAt")
    rt_exp = oauth.get("refreshTokenExpiresAt")
    refresh_note = None
    can_refresh = cfg.get("refresh_claude_token", True) and (stored is None or cred_file.writable(stored))
    access_due = bool(exp) and exp / 1000 < now + 60
    keepalive_due = (bool(rt_exp) and rt_exp / 1000 < now + KEEPALIVE_SEC
                     and now - (db.get_kv("claude_keepalive_at") or 0) >= KEEPALIVE_RETRY_SEC)
    if token and can_refresh and (access_due or keepalive_due):
        if keepalive_due:
            db.set_kv("claude_keepalive_at", now)
        new, err = _refresh_claude(cred_file, db)
        if new:
            token, exp = new["accessToken"], new.get("expiresAt")
            rt_exp = new.get("refreshTokenExpiresAt") or rt_exp
        refresh_note = err
    if rt_exp:
        result["login_until"] = rt_exp / 1000
    if not token:
        result.update(status="no_credentials", message="No OAuth token (API key login?)")
    elif exp and exp / 1000 < now:
        if not can_refresh:
            result.update(status="relogin", message=CLAUDE_OPEN)
        elif (refresh_note == "relogin" or (rt_exp and rt_exp / 1000 < now)
              or (refresh_note == "recent_failure" and cached.get("status") == "relogin")):
            result.update(status="relogin", message="Claude sign-in ended. Right-click → Sign in to Claude")
        else:
            msg = {"offline": "Token refresh failed (check your connection)"}.get(
                refresh_note, "Login expired. Retrying shortly")
            # it renews by itself: keep the last values, do not ask for a sign-in
            result.update(status="offline", message=msg)
    else:
        try:
            try:
                data = _get_usage(token)
            except urllib.error.HTTPError as e:
                if e.code not in (401, 403):
                    raise
                # the token was revoked early (e.g. replaced elsewhere): refresh once and retry
                new, err = _refresh_claude(cred_file, db) if can_refresh else (None, "relogin")
                if not new:
                    raise _Relogin(err)
                refresh_note = err or refresh_note
                data = _get_usage(new["accessToken"])
            windows = []
            for key, v in data.items():
                if not _claude_window(key) or not isinstance(v, dict) or v.get("utilization") is None:
                    continue
                label, order = CLAUDE_LABELS.get(key, (key.replace("_", " "), 9))
                windows.append({"key": key, "label": label, "order": order,
                                "window_minutes": 300 if key == "five_hour" else 10080 if key.startswith("seven_day") else None,
                                "used_percent": float(v["utilization"]),
                                "resets_at": parse_ts(v.get("resets_at"))})
            windows.sort(key=lambda w: w["order"])
            result.update(windows=windows, fetched_at=now)
            extra = data.get("extra_usage")
            if isinstance(extra, dict) and extra.get("is_enabled"):
                result["extra"] = {k: extra.get(k) for k in
                                   ("monthly_limit", "used_credits", "utilization")}
        except _Relogin as e:
            if not can_refresh:
                result.update(status="relogin", message=CLAUDE_OPEN)
            elif str(e) == "relogin":
                result.update(status="relogin", message="Claude sign-in ended. Right-click → Sign in to Claude")
            else:
                result.update(status="auth", message="Couldn't renew the Claude sign-in. Retrying later")
        except urllib.error.HTTPError as e:
            if e.code == 429:
                result.update(status="rate_limited", backoff_until=now + 900,
                              message="Rate limited (showing cached values)")
            elif e.code in (401, 403):
                result.update(status="relogin", message="Claude sign-in ended. Right-click → Sign in to Claude")
            else:
                result.update(status="error", message=f"HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            result.update(status="offline", message=f"Connection failed: {getattr(e, 'reason', e)}")
    if refresh_note == "not_saved" and result["status"] == "ok" and str(cred_file) in _pending:
        result["message"] = "Renewed Claude sign-in could not be saved yet. Retrying"
    db.set_kv("claude_limits", result)
    return result


PLAN_NAMES = {"plus": "Plus", "pro": "Pro", "team": "Team", "business": "Business",
              "self_serve_business_prolite": "Business Premium",  # Business workspace, Premium (Pro-level Codex) seat
              "enterprise": "Enterprise",
              "free": "Free", "edu": "Edu"}


def _codex_one(snap, now):
    out = {"windows": [], "plan": PLAN_NAMES.get(snap.get("plan"), snap.get("plan")),
           "fetched_at": snap.get("ts"), "account": snap.get("account")}
    for w in snap["windows"]:
        reset = w.get("resets_at")
        stale = bool(reset and reset < now)  # window already rolled over since last use
        out["windows"].append({
            "key": w["key"], "label": _window_label(w.get("window_minutes")),
            "window_minutes": w.get("window_minutes"),
            "used_percent": 0.0 if stale else w["used_percent"],
            "resets_at": None if stale else reset,
            "note": "Reset" if stale else "",
        })
    order = {"5h": 0, "Weekly": 1}
    out["windows"].sort(key=lambda w: order.get(w["label"], 5))
    return out


def codex_limits(db):
    snaps = list((db.get_kv("codex_limits_by_account") or {}).values())
    now = time.time()
    try:  # live quotas of accounts that ClaudeRipple uses for GPT inside Claude Code
        from .ripple import chatgpt_snapshots
        live = chatgpt_snapshots()
    except Exception:
        live = []
    # ClaudeRipple reads each quota from that account's own responses. While its window is still open,
    # a logged snapshot with other reset times was answered by another account despite the session's label.
    held = {s["account"]: s for s in live}
    snaps = [s for s in snaps if s.get("account") not in held or same_quota(s, held[s["account"]])
             or not any((w.get("resets_at") or 0) > now for w in held[s["account"]]["windows"])] + live
    out = {"source": "codex", "windows": [], "accounts": [], "status": "ok", "message": ""}
    if not snaps:
        out.update(status="no_data", message="No quota information in Codex logs yet")
        return out
    if any(s.get("account") for s in snaps):
        snaps = [s for s in snaps if s.get("account")]  # old logs carried no account id
    # newest first; the account ClaudeRipple is sending with right now leads when it reports one
    snaps.sort(key=lambda s: -(s.get("ts") or 0))
    # Two snapshots belong to the same quota when their windows reset at the same moments
    # (a plan-less snapshot from newer Codex builds and a labelled one, or old keying).
    # Keep the newest values and borrow the plan name from any snapshot in the group.
    uniq = []
    for s in snaps:  # newest first
        hit = next((u for u in uniq if u.get("limit_id") == s.get("limit_id")
                    and u.get('account') == s.get('account')
                    and ((s.get("plan") and s.get("plan") == u.get("plan")) or same_quota(u, s))), None)
        if hit is None:
            uniq.append(dict(s))
        elif not hit.get("plan") and s.get("plan"):
            hit["plan"] = s["plan"]
    for u in uniq:
        if not u.get("plan") and u.get("plan_guess"):
            u["plan"] = u["plan_guess"]
    # an older entry with the same plan name is a stale copy of a newer one
    seen, kept = set(), []
    for u in uniq:
        k = (u.get("account") or u.get("plan"), u.get("limit_id"))
        if k not in seen:
            seen.add(k); kept.append(u)
    uniq = kept
    accts = [_codex_one(s, now) for s in uniq]
    # same plan twice -> add a short account suffix so they can be told apart
    plans = [a["plan"] for a in accts]
    for a in accts:
        if plans.count(a["plan"]) > 1 and a.get("account"):
            a["plan"] = f"{a['plan']} ·{a['account'][:4]}"
    out["accounts"] = accts
    out["windows"] = accts[0]["windows"]          # most recently used account first
    out["plan"] = accts[0]["plan"]
    out["fetched_at"] = accts[0]["fetched_at"]
    age = now - (accts[0]["fetched_at"] or now)
    if age > 3600:
        h = int(age // 3600)
        out["message"] = f"Last Codex usage ({h}h ago)" if h < 48 else f"Last Codex usage ({h // 24}d ago)"
    return out


class _NoBalanceRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the API key to a redirect target, even on the same host.
        return None


def _deepseek_balance(data):
    if not isinstance(data, dict) or not isinstance(data.get('is_available'), bool):
        raise ValueError('invalid balance response')
    infos = data.get('balance_infos')
    if not isinstance(infos, list):
        raise ValueError('invalid balance list')
    balance = []
    for info in infos:
        if not isinstance(info, dict) or info.get('currency') not in ('USD', 'CNY'):
            raise ValueError('invalid balance currency')
        row = {'currency': info['currency']}
        for dest, src in (('total', 'total_balance'), ('granted', 'granted_balance'),
                          ('topped_up', 'topped_up_balance')):
            value = info.get(src)
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise ValueError('invalid balance amount')
            row[dest] = float(value)
            if not math.isfinite(row[dest]):
                raise ValueError('invalid balance amount')
        balance.append(row)
    return balance


def fetch_deepseek(db, force=False):
    key = os.environ.get('DEEPSEEK_API_KEY')
    if not key:
        return None
    cached = db.get_kv('deepseek_limits') or {}
    now = time.time()
    min_gap = paths.load_config().get('limits_interval_sec', 300)
    if not force and now - cached.get('checked_at', 0) < min_gap:
        return cached
    result = {'source': 'deepseek', 'status': 'ok', 'message': '', 'checked_at': now,
              'windows': [], 'available': cached.get('available', False),
              'balance': cached.get('balance', [])}
    try:
        request = urllib.request.Request(DEEPSEEK_URL, headers={
            'Authorization': 'Bearer ' + key, 'Accept': 'application/json',
            'User-Agent': 'token-tracker'})
        # its own opener (no redirects), so it adds the bundled roots itself
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls.context()), _NoBalanceRedirect())
        with opener.open(request, timeout=15) as response:
            data = json.loads(response.read().decode('utf-8'))
        balance = _deepseek_balance(data)
        result.update(available=data['is_available'], balance=balance)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            result.update(status='auth', message='Check the DeepSeek API key')
        else:
            result.update(status='error', message=f'HTTP {e.code}')
        e.close()
    except (urllib.error.URLError, TimeoutError, OSError):
        result.update(status='offline', message='Could not fetch DeepSeek balance (showing cached values)')
    except (ValueError, OverflowError):
        result.update(status='error', message='Invalid DeepSeek balance response')
    db.set_kv('deepseek_limits', result)
    return result


def all_limits(db, force=False):
    from .sources import enabled
    from .google_limits import fetch
    providers = {
        'claude': lambda: fetch_claude(db, force=force),
        'codex': lambda: codex_limits(db),
        'gemini': lambda: fetch(db, 'gemini', force),
        'antigravity': lambda: fetch(db, 'antigravity', force),
    }
    out = {}
    for source in enabled():
        try:
            if source in providers:
                out[source] = providers[source]()
            elif source in ('chatgpt', 'gemini_web'):
                out[source] = {'source': source, 'windows': [], 'status': 'unsupported',
                    'message': 'Web token usage and model quotas cannot be fetched automatically. CLI usage is separate.'}
        except Exception:
            out[source] = {'source': source, 'windows': [], 'status': 'error',
                           'message': 'Could not fetch limits for this app'}
    if os.environ.get('DEEPSEEK_API_KEY'):
        out['deepseek'] = fetch_deepseek(db, force=force)
    return out
