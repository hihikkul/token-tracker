"""Always-on-top limits bar (tkinter, standard library only).

One flat line, about taskbar height:  ◔ Claude 72%  │  ◕ Codex 88%
Each tool shows what is left of its 5-hour window. Hover for every window and its
reset time, double-click for the dashboard, right-click for the menu, drag to move.

On Windows the bar also has a taskbar button whose icon is a gauge with the lowest
5-hour remaining %, so the numbers stay visible while the bar is minimized.
"""
import base64
import hashlib
import math
import os
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from . import icon, paths, sources, updater
from .sources import enabled, connected

C = {
    "bg": "#141416", "edge": "#2e2e33", "ink": "#f4f4f5", "ink2": "#a1a1aa", "muted": "#6b6b73",
    "track": "#2e2e33", "pill": "#26262b", "tip": "#1c1c1f", "menu_hi": "#2b2b30",
    "claude": "#e8794a", "codex": "#5b9cf5", "gemini": "#34c08b",
    "antigravity": "#34c08b", "chatgpt": "#5b9cf5", "gemini_web": "#34c08b",
    "deepseek": "#8b9bff",
    "good": "#3fb950", "warning": "#e3b341", "serious": "#f0883e", "critical": "#f85149",
}
SHORT = {**sources.BUILTIN, 'claude': 'Claude', 'gemini': 'Gemini CLI'}
PROVIDER_COLORS = ('#c084fc', '#2dd4bf', '#f472b6', '#a3c95b', '#f0b86a', '#67c8e4')


def source_color(src):
    if src in C:
        return C[src]
    index = int.from_bytes(hashlib.sha256(src.encode('utf-8')).digest()[:4], 'big')
    return PROVIDER_COLORS[index % len(PROVIDER_COLORS)]


def short_name(src):
    return SHORT.get(src) or sources.display_name(src)


def balance_text(lim):
    amounts = []
    for row in lim.get('balance') or []:
        try:
            total = float(row['total'])
            currency = row['currency']
            if math.isfinite(total) and currency in ('USD', 'CNY'):
                symbol = '$' if currency == 'USD' else '¥'
                amounts.append(f'{symbol}{total:.2f}')
        except (ValueError, TypeError, KeyError):
            continue
    return ' / '.join(amounts)


def window_letter(w):
    """One character for the ring: 5 for the 5-hour window, W for weekly, D for daily."""
    if not w:
        return ""
    label = w.get("label") or ""
    mins = w.get("window_minutes") or (300 if label in ("5h", "5시간") else 10080 if label.startswith(("Weekly", "주간")) else None)
    if not mins:
        return ""
    m = int(mins)
    return "5" if 280 <= m <= 320 else "W" if 9900 <= m <= 10200 else "D" if m == 1440 else ""


def pace_left(w):
    """Share of the window's time still to go (0..1), or None when its length is unknown."""
    label = w.get("label") or ""
    mins = w.get("window_minutes") or (300 if label in ("5h", "5시간") else 10080 if label.startswith(("Weekly", "주간")) else None)
    if not mins or not w.get("resets_at"):
        return None
    left = (float(w["resets_at"]) - time.time()) / (mins * 60)
    return left if 0 < left <= 1 else None


def needs_signin(src, lim):
    """Claude was set up on this PC but its login can no longer be renewed by itself."""
    return src == "claude" and lim.get("status") in ("relogin", "auth", "expired")


SIGNIN_SOON_SEC = 3 * 86400


def signin_ends(src, lim):
    """When a Claude login that still works will end, once that is less than three days away."""
    end = lim.get("login_until")
    if src == "claude" and end and not needs_signin(src, lim) and 0 < end - time.time() < SIGNIN_SOON_SEC:
        t = time.localtime(end)
        return f"{t.tm_mon}/{t.tm_mday} {t.tm_hour:02d}:{t.tm_min:02d}"
    return None


DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
STATUS = {
    "no_credentials": "Not signed in on this PC",
    "expired": "Login expired. Retrying shortly",
    "relogin": "Sign-in ended. Click Sign in",
    "no_data": "No data yet",
    "rate_limited": "Rate limited. Showing last values",
    "offline": "Offline. Showing last values",
    "auth": "Sign-in failed. Run /login in Claude Code",
    "error": "Couldn't fetch limits",
    "unsupported": "No limit data available",
}
MAC = sys.platform == "darwin"
RIGHT_CLICK = "<Button-2>" if MAC else "<Button-3>"  # Tk on macOS reports the right button as 2
RELEASES = "https://github.com/hihikkul/token-tracker/releases/latest"
FONT = "Segoe UI"
NUM_FONT = "Segoe UI"
# bar height (about a taskbar button) and ring size (room for the 5 / W letter inside);
# Tk on macOS draws one point per pixel, so the Windows sizes look oversized there
H, GAUGE, GAP = (28, 20, 8) if sys.platform == "darwin" else (36, 26, 12)
RADIUS, INSET = 10, 3  # macOS rounded panel; the inset keeps the square content inside the corners


def mac_panel(win, bg, edge):
    """Borderless Tk windows are square on macOS: draw a rounded panel on a transparent window.
    Returns the frame to fill and fit(width, height) to resize the panel; None if Tk can't."""
    try:
        win.configure(bg="systemTransparent")
        win.attributes("-transparent", True)
    except tk.TclError:
        win.configure(bg=bg)
        return None
    shape = tk.Canvas(win, bg="systemTransparent", highlightthickness=0, bd=0)
    shape.pack(fill="both", expand=True)
    inner = tk.Frame(shape, bg=bg)
    item = shape.create_window(INSET, INSET, window=inner, anchor="nw")

    def fit(width=None, height=None):
        if width is not None:
            shape.itemconfigure(item, width=width - 2 * INSET, height=height - 2 * INSET)
        win.update_idletasks()
        w = width or inner.winfo_reqwidth() + 2 * INSET
        h = height or inner.winfo_reqheight() + 2 * INSET
        shape.configure(width=w, height=h)
        shape.delete("panel")
        x0, y0, x1, y1, r = .5, .5, w - .5, h - .5, RADIUS
        shape.create_polygon(x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
                             x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0, smooth=True,
                             fill=bg, outline=edge, tags="panel")
        shape.tag_lower("panel")
    return shape, inner, fit


def pick_fonts(root, wanted, wanted_num):
    """User font if installed, else Segoe UI Variable (Windows 11), else Segoe UI, else Tk's default."""
    fams = set(tkfont.families(root))

    def first(*names):
        for n in names:
            if n and n in fams:
                return n
        return tkfont.nametofont("TkDefaultFont").actual("family")
    text = first(wanted, "Segoe UI Variable Text", "Segoe UI",
                 "SF Pro Text", "Helvetica Neue")
    num = first(wanted_num, "Segoe UI Variable Display",
                "Segoe UI Variable Text", "Segoe UI", "SF Pro Display", "SF Pro Text", "Helvetica Neue")
    return text, num


def until(ts):
    s = max(0, int(ts - time.time()))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    return f"{d}d {h}h" if d else f"{h}h {m}m" if h else f"{max(m, 1)}m"


def reset_ko(ts):
    if not ts:
        return ""
    m = max(1, int(ts - time.time()) // 60)
    d, h = m // 1440, m // 60 % 24
    return (f"{d}일 {h}시간" if d else f"{h}시간 {m % 60}분" if h else f"{m}분") + " 후 초기화"


def reset_in(ts):
    t = time.localtime(ts)
    if ts - time.time() >= 86400:
        return f"Resets in {until(ts)} · {DAYS[t.tm_wday]} {t.tm_mon}/{t.tm_mday}"
    return f"Resets in {until(ts)}"


def clock(ts):
    t = time.localtime(ts)
    if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M", t)
    return f"{DAYS[t.tm_wday]} {t.tm_mon}/{t.tm_mday} {time.strftime('%H:%M', t)}"


def wlabel(label):
    """'5시간' -> '5h', '주간' -> 'Weekly', '주간 Opus' -> 'Weekly Opus', '주간 앱' -> 'Weekly Apps'."""
    return (label.replace("5시간", "5h").replace("주간", "Weekly").replace("앱", "Apps")
            .replace("한도", "Limit").replace("시간", "h").replace("일", "d"))


def sev(used):
    return "critical" if used >= 90 else "serious" if used >= 75 else "warning" if used >= 50 else "good"


def ring_color(src, used):
    """Healthy windows wear the tool's color; from half used on, the warning scale takes over."""
    return source_color(src) if used < 50 else C[sev(used)]


def num_color(used):
    return C[sev(used)] if used >= 75 else C["ink"]


def rgb(hex_color):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def tooltip_geometry(anchor, size, bounds):
    """Prefer above; fit below when needed, or use the larger side with scrolling."""
    rx, ry, rw, rh = anchor
    tw, th = size
    left, top, right, bottom = bounds
    gap = 8
    above, below = max(0, ry - top - gap), max(0, bottom - ry - rh - gap)
    up = th <= above or (th > below and above >= below)
    height = min(th, max(1, above if up else below))
    width = min(tw, right - left)
    x = max(left, min(rx + rw - width, right - width))
    y = ry - height - gap if up else ry + rh + gap
    return x, max(top, min(y, bottom - height)), width, height


# ---------------------------------------------------------------- Windows chrome
class Win:
    """Small ctypes helpers; every call is a no-op off Windows or if the API is missing."""
    ok = os.name == "nt"

    @staticmethod
    def hwnd(root):
        import ctypes
        from ctypes import wintypes
        get_parent = ctypes.windll.user32.GetParent
        get_parent.argtypes = [wintypes.HWND]
        get_parent.restype = wintypes.HWND
        return get_parent(root.winfo_id())

    @classmethod
    def app_id(cls, name="hihikkul.token-tracker"):
        """Own taskbar identity, so the button shows our icon instead of Python's."""
        if not cls.ok:
            return
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(name)
        except (AttributeError, OSError):
            pass

    @classmethod
    def set_icon(cls, root, filename):
        if not cls.ok:
            return
        import ctypes
        from ctypes import wintypes
        user = ctypes.windll.user32
        user.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR,
                                   wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.LoadImageW.restype = wintypes.HANDLE
        user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user.SendMessageW.restype = wintypes.LPARAM
        user.GetParent.argtypes = [wintypes.HWND]
        user.GetParent.restype = wintypes.HWND
        user.DestroyIcon.argtypes = [wintypes.HANDLE]
        user.DestroyIcon.restype = wintypes.BOOL
        handles = [user.LoadImageW(None, str(filename), 1, size, size, 0x10) for size in (16, 32)]
        if not all(handles):
            for handle in handles:
                if handle:
                    user.DestroyIcon(handle)
            return
        for hwnd in (root.winfo_id(), user.GetParent(root.winfo_id())):
            if hwnd:
                for kind, handle in enumerate(handles):
                    user.SendMessageW(hwnd, 0x80, kind, handle)  # WM_SETICON small / large
        old = getattr(root, '_native_icons', [])
        root._native_icons = handles
        for handle in old:
            user.DestroyIcon(handle)

    @classmethod
    def dpi_aware(cls):
        """Crisp text on scaled displays instead of a blurry bitmap stretch."""
        if not cls.ok:
            return
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass

    @classmethod
    def show_in_taskbar(cls, root):
        """A borderless (overrideredirect) window is hidden from the taskbar; put it back."""
        if not cls.ok:
            return
        try:
            import ctypes
            u = ctypes.windll.user32
            h = cls.hwnd(root)
            GWL_EXSTYLE, GWL_STYLE = -20, -16
            ex = u.GetWindowLongW(h, GWL_EXSTYLE)
            u.SetWindowLongW(h, GWL_EXSTYLE, (ex & ~0x00000080) | 0x00040000)  # -TOOLWINDOW +APPWINDOW
            st = u.GetWindowLongW(h, GWL_STYLE)
            u.SetWindowLongW(h, GWL_STYLE, st | 0x00020000)  # MINIMIZEBOX: taskbar click minimizes
            root.withdraw()
            root.after(10, root.deiconify)
        except (AttributeError, OSError):
            pass

    @classmethod
    def work_area(cls, root):
        if cls.ok:
            import ctypes
            from ctypes import wintypes
            class MonitorInfo(ctypes.Structure):
                _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                            ('work', wintypes.RECT), ('flags', wintypes.DWORD)]
            user = ctypes.windll.user32
            user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user.MonitorFromWindow.restype = wintypes.HANDLE
            user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            if user.GetMonitorInfoW(user.MonitorFromWindow(cls.hwnd(root), 2), ctypes.byref(info)):
                r = info.work
                return r.left, r.top, r.right, r.bottom
        return (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())

    @classmethod
    def minimize(cls, root):
        """Minimize the existing wrapper without recreating a borderless Tk window."""
        if not cls.ok:
            return False
        import ctypes
        from ctypes import wintypes
        show = ctypes.windll.user32.ShowWindow
        show.argtypes = [wintypes.HWND, ctypes.c_int]
        show.restype = wintypes.BOOL
        show(cls.hwnd(root), 6)  # SW_MINIMIZE; preserve APPWINDOW and the native icon
        return True

    @classmethod
    def round_corners(cls, win, border=None, small=False):
        """Windows 11 rounded corners and border color (ignored on Windows 10)."""
        if not cls.ok:
            return
        try:
            import ctypes
            h = cls.hwnd(win)
            dwm = ctypes.windll.dwmapi
            pref = ctypes.c_int(3 if small else 2)  # DWMWCP_ROUNDSMALL / DWMWCP_ROUND
            dwm.DwmSetWindowAttribute(h, 33, ctypes.byref(pref), ctypes.sizeof(pref))
            if border:
                r, g, b = rgb(border)
                col = ctypes.c_uint(r | (g << 8) | (b << 16))
                dwm.DwmSetWindowAttribute(h, 34, ctypes.byref(col), ctypes.sizeof(col))
        except (AttributeError, OSError):
            pass


class Widget:
    _fit = _tip_panel = None  # macOS rounded panels
    _menu_bar = None
    _hidden = False
    _note_text = ""

    def __init__(self, engine, dashboard_url):
        self.engine = engine
        self.url = dashboard_url
        self.cfg = paths.load_config()
        wc = self.cfg.setdefault("widget", {})
        self.show = enabled(self.cfg)
        self._source_selection = tuple(self.show)
        self._noted_sources = set()
        self.taskbar = bool(wc.get("taskbar", True)) and Win.ok       # Windows taskbar button
        self.live_icon = bool(wc.get("taskbar", True)) and (Win.ok or MAC)  # gauge on the taskbar / Dock icon
        Win.dpi_aware()
        if self.taskbar:
            Win.app_id()
        self.root = tk.Tk()
        global FONT, NUM_FONT
        FONT, NUM_FONT = pick_fonts(self.root, wc.get("font"), wc.get("number_font"))
        self.root.title("Token Tracker")
        self.engine.update_callback = lambda latest=None: self.root.after(0, lambda: self._update(manual=True, known=latest))
        try:
            self.root.iconbitmap(default=str(paths.APP_ROOT / "assets" / "token-tracker.ico"))
        except (tk.TclError, AttributeError):
            pass
        self.root.overrideredirect(True)
        self.root.configure(bg=C["bg"])
        panel = mac_panel(self.root, C["bg"], C["edge"]) if MAC else None
        self._fit = panel[2] if panel else None
        self.root.attributes("-topmost", bool(wc.get("topmost", True)))
        try:
            self.root.attributes("-alpha", float(wc.get("opacity", 0.96)))
        except tk.TclError:
            pass

        # 1px edge drawn by the frame on Windows 10; Windows 11 adds its own rounded border
        if panel:
            self._shape, self.frame = panel[0], panel[1]
        else:
            self.frame = tk.Frame(self.root, bg=C["bg"], highlightthickness=1, highlightbackground=C["edge"])
            self.frame.pack(fill="both", expand=True)
        self.bar = tk.Frame(self.frame, bg=C["bg"], height=H - 2)
        self.bar.pack(fill="both", expand=True, padx=GAP)
        self.status = tk.Label(self.frame, text="", bg=C["bg"], fg=C["muted"], font=(FONT, 9))
        self._rings = {}
        self._last_draw = 0
        self._last_min = None
        self._icon_key = object()
        self._icon_pool = ThreadPoolExecutor(max_workers=1)
        self._icon_job = None
        self._icons = []
        self.tip = None
        self._tip_job = None
        self._build_menu()
        for w in (self.root,):
            w.bind(RIGHT_CLICK, self._popup)
        self._draw()
        self._place(wc)
        if MAC:
            self.root.createcommand("::tk::mac::ReopenApplication", self.open_dashboard)  # Dock icon click
            self._mac_display(wc.get("mac_display"))
            self.root.after(10_000, self._check_menu_bar)
            self.root.after(100, self._menu_clicks)
        Win.round_corners(self.root, C["edge"])
        if self.taskbar:
            Win.show_in_taskbar(self.root)
            self.root.after(100, self._restore_icon)
            self.root.bind("<Map>", self._on_map)
        self.root.bind("<Enter>", self._hover_in)
        self.root.bind("<Leave>", self._hover_out)
        if MAC:  # a borderless window gets no reliable Enter/Leave on macOS
            self.root.after(300, self._poll_hover)
        self.root.after(300, self._tick)
        if self.cfg.get("auto_update", True):
            self.root.after(20_000, self._auto_update)

    # ------------------------------------------------------------ macOS menu bar
    def _mac_display(self, mode):
        """'menubar' (default), 'widget' or 'both'. Without a menu bar item the widget always shows."""
        if mode == "widget":
            if self._menu_bar is not None:
                self._menu_bar.remove()
                self._menu_bar = None
        elif self._menu_bar is None:
            try:
                from .mac_menu import MenuBar
                self._menu_bar = MenuBar()
            except ImportError as e:
                updater.log(f"menu bar unavailable, showing the widget: {e}")
        self._show_widget(self._menu_bar is None or mode == "both")
        self._update_menu_bar()

    def _show_widget(self, show):
        self._hidden = not show
        if self._hidden:
            self._hide_tip()
            self.root.withdraw()
        elif self.root.state() == "withdrawn":
            self.root.deiconify()

    def _check_menu_bar(self):
        """Never leave the user with neither: show the widget while the menu bar has no place for us."""
        if self._menu_bar is not None and self.cfg.get("widget", {}).get("mac_display") != "both":
            placed = self._menu_bar.placed()
            if placed != self._hidden:
                updater.log("menu bar item placed" if placed else "no place in the menu bar, showing the widget")
                self._show_widget(not placed)
        self.root.after(60_000, self._check_menu_bar)

    def _menu_clicks(self):
        actions = {"dashboard": self.open_dashboard, "refresh": self.refresh, "signin": self.sign_in_claude,
                   "settings": self.open_settings, "update": lambda: self._update(manual=True),
                   "download": lambda: webbrowser.open(RELEASES), "quit": self.quit}
        while self._menu_bar is not None and self._menu_bar.clicks:
            key = self._menu_bar.clicks.popleft()
            actions[key]()
            if key == "quit":
                return
        self.root.after(100, self._menu_clicks)

    def _menu_bar_data(self, limits):
        entries, sections, spoken = [], [], []
        signin = False
        for src, name, lim in self._visible_limits(limits):
            balance = balance_text(lim)
            if balance and not self._accounts(lim):
                entries.append((None, source_color(src), f"{short_name(src)} {balance}"))
                spoken.append(f"{short_name(src)} {balance}")
                sections.append(dict(name=name, color=source_color(src), plan=None, rows=[], notes=[f"잔액 {balance}"]))
                continue
            ends = signin_ends(src, lim)
            signin = signin or needs_signin(src, lim) or bool(ends)
            if needs_signin(src, lim) and not connected(lim):
                entries.append((0, source_color(src), "로그인"))
                spoken.append(f"{short_name(src)} 로그인 필요")
                sections.append(dict(name=name, color=source_color(src), plan=None, rows=[],
                                     notes=["로그인이 끝났어요. 다시 로그인해 주세요."]))
                continue
            w = self._most_used_window(lim)
            if w:
                left = max(0, 100 - float(w["used_percent"]))
                entries.append((left / 100, "critical" if left <= 10 else source_color(src), f"{left:.0f}%"))
                spoken.append(f"{short_name(src)} {left:.0f}% 남음")
            for plan, wins, _ in self._accounts(lim) or [(None, [], None)]:
                rows = []
                for w in self._tip_windows(src, wins):
                    left = max(0, 100 - float(w["used_percent"]))
                    rows.append(dict(label="가장 적게 남은 한도" if w["label"] == "Lowest remaining" else w["label"],
                                     note=reset_ko(w.get("resets_at")), left=left,
                                     color="critical" if left <= 10 else source_color(src), pace=pace_left(w)))
                sections.append(dict(name=name, color=source_color(src), plan=plan, rows=rows,
                                     notes=[] if rows else ["아직 데이터가 없어요"]))
            if lim.get("status") in ("rate_limited", "offline", "auth", "expired", "relogin", "error"):
                sections[-1]["notes"].append("새 값을 받지 못해 마지막 값을 보여 줘요")
            if ends:
                sections[-1]["notes"].append(f"로그인이 {ends}에 끝나요. 미리 다시 로그인해 주세요.")
        actions = [("signin", "Claude 로그인…")] if signin else []
        actions += [("dashboard", "대시보드 열기"), ("refresh", "새로고침"), ("settings", "설정")]
        offered = getattr(self, "_offered", None)
        actions.append(("download", f"v{offered} 내려받기") if offered else ("update", "업데이트 확인"))
        actions.append(("quit", "종료"))
        actions.append((None, self._note_text or f"token-tracker v{updater.local_version()}"))
        return entries or [(0, C["muted"], "—")], sections, actions, "Token Tracker · " + " · ".join(spoken)

    def _update_menu_bar(self):
        if self._menu_bar is not None:
            self._menu_bar.update(*self._menu_bar_data(self.engine.snapshot.get("limits") or {}))

    def _place(self, wc):
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = self.root.winfo_reqwidth()
        x = wc.get("x") if wc.get("x") is not None else sw - w - 24
        y = wc.get("y") if wc.get("y") is not None else sh - 64 - H
        x = max(0, min(int(x), max(0, sw - w)))
        y = max(0, min(int(y), sh - 20))
        self.root.geometry(f"+{x}+{y}")

    # ---------------------------------------------------------------- menu
    def _build_menu(self):
        m = tk.Menu(self.root, tearoff=0, bg=C["tip"], fg=C["ink"], activebackground=C["menu_hi"],
                    activeforeground=C["ink"], disabledforeground=C["muted"], bd=0, relief="flat",
                    font=(FONT, 9))
        m.add_command(label="Open Dashboard", command=self.open_dashboard)
        m.add_command(label="Refresh Now", command=self.refresh)
        m.add_command(label="Sign in to Claude…", command=self.sign_in_claude)
        m.add_command(label="Check for Updates", command=lambda: self._update(manual=True))
        if self.taskbar:
            m.add_command(label="Minimize to Taskbar", command=self.minimize)
        self._top = tk.BooleanVar(value=bool(self.root.attributes("-topmost")))
        m.add_checkbutton(label="Always on Top", variable=self._top, command=self.toggle_topmost,
                          selectcolor=C["ink"])
        m.add_separator()
        m.add_command(label="Settings", command=self.open_settings)
        m.add_command(label="Quit", command=self.quit)
        m.add_separator()
        m.add_command(label=f"token-tracker v{updater.local_version()}", state="disabled")
        self.menu = m

    def _popup(self, e):
        self._hide_tip()
        self.menu.tk_popup(e.x_root, e.y_root)

    def _bind_drag(self, w):
        w.bind("<ButtonPress-1>", self._drag_start)
        w.bind("<B1-Motion>", self._drag)
        w.bind("<ButtonRelease-1>", self._drag_end)
        w.bind("<Double-Button-1>", lambda e: self.open_dashboard())
        w.bind(RIGHT_CLICK, self._popup)
        w.configure(cursor="fleur")

    def _drag_start(self, e):
        self._hide_tip()
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _drag_end(self, e):
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.cfg["widget"]["x"], self.cfg["widget"]["y"] = x, y
        # only the position: self.cfg can be up to a second old, and saving all of it would
        # undo a ranking join or settings change made in the dashboard meanwhile
        paths.update_config(lambda cfg: cfg.setdefault("widget", {}).update(x=x, y=y))

    # --------------------------------------------------------------- actions
    def open_dashboard(self):
        webbrowser.open(self.url)

    def open_settings(self):
        webbrowser.open(self.url.rstrip('/') + '/#v=settings')

    def sign_in_claude(self):
        """Open a terminal running `claude auth login`; pick the new login up once it is saved."""
        import subprocess
        hint = "Claude Code CLI not found. Install it from https://claude.com/claude-code and try again."
        try:
            if os.name == "nt":
                subprocess.Popen(f'start "Claude sign-in" cmd /k "claude auth login || echo. & echo {hint}"',
                                 shell=True)
            elif MAC:
                subprocess.Popen(["osascript", "-e",
                                  'tell application "Terminal" to do script "claude auth login"',
                                  "-e", 'tell application "Terminal" to activate'])
            else:
                subprocess.Popen(["x-terminal-emulator", "-e", "claude auth login"])
        except OSError:
            self._note("Run `claude auth login` in a terminal", 10000)
            return
        try:
            self.engine.db.set_kv("claude_refresh_failed_at", 0)
        except Exception:
            pass
        self._note("Finish signing in, then limits come back", 15000)
        for sec in (30, 90, 180, 300):
            self.root.after(sec * 1000, self.refresh)

    def refresh(self):
        self._note("Refreshing…", 0)

        def work():
            self.engine.refresh(force_limits=True)
            self.root.after(0, lambda: self._note("", 0))
        threading.Thread(target=work, daemon=True).start()

    def minimize(self):
        """Keep the Windows taskbar wrapper intact while minimizing."""
        self._hide_tip()
        if Win.minimize(self.root):
            return
        self.root.overrideredirect(False)
        self.root.iconify()

    def _on_map(self, e):
        if e.widget is self.root:
            self.root.after(100, self._restore_icon)
        if e.widget is self.root and not self.root.overrideredirect() and self.root.state() == "normal":
            self.root.overrideredirect(True)
            self.root.after(10, lambda: (Win.show_in_taskbar(self.root), Win.round_corners(self.root, C["edge"])))

    def _restore_icon(self):
        if self._icons:
            self.root.iconphoto(True, *self._icons)
            if Win.ok:
                Win.set_icon(self.root, paths.data_dir() / 'taskbar.ico')

    def toggle_topmost(self):
        v = bool(self._top.get())
        self.root.attributes("-topmost", v)
        self.cfg["widget"]["topmost"] = v
        paths.update_config(lambda cfg: cfg.setdefault("widget", {}).update(topmost=v))

    def _note(self, text, ms=6000):
        """Short status text at the end of the bar ('Refreshing…', update results)."""
        self._note_text = text
        self._update_menu_bar()
        if text:
            self.status.configure(text=text)
            self.status.pack(side="right", padx=(0, 12), before=self.bar) if not self.status.winfo_ismapped() else None
        else:
            self.status.pack_forget()
        if ms:
            self.root.after(ms, lambda: self._note("", 0) if self.status.cget("text") == text else None)

    # ---------------------------------------------------------------- update
    def _auto_update(self):
        self._update(manual=False)
        hours = float(self.cfg.get("update_check_hours", 1))
        self.root.after(int(hours * 3600 * 1000), self._auto_update)

    def _offer_download(self, version, error=None):
        if not getattr(self, '_offered', None):
            self.menu.insert_command(0, label=f'Download v{version}', command=lambda: webbrowser.open(RELEASES))
        elif self._offered != version:
            self.menu.entryconfigure(0, label=f'Download v{version}')
        self._offered = version
        text = f'Update failed: {error}' if error else f'v{version} available'
        self._note(f'{text} · right-click to download', 20000)

    def _update(self, manual, known=None):
        if getattr(self, '_updating', False):
            return
        frozen = updater.is_frozen()
        if frozen and not updater.can_self_update():
            self._updating = True
            if manual:
                self._note('Checking…', 0)
            def check():
                try:
                    new = updater.check()
                except Exception:
                    self._updating = False
                    if manual:
                        self.root.after(0, lambda: self._note('Update check failed', 10000))
                    return
                self._updating = False
                if not new and manual:
                    self.root.after(0, lambda: self._note(f'Up to date (v{updater.local_version()})'))
                if new and not getattr(self, "_offered", None):
                    self.root.after(0, lambda: self._offer_download(new))
            threading.Thread(target=check, daemon=True).start()
            return
        if frozen and not manual and not self.cfg.get('auto_update', True):
            return
        if manual:
            self._note("Checking…", 0)
        self._updating = True

        def work():
            new = None
            try:
                t0 = time.time()
                new = known or updater.check()
                updater.log(f"check {time.time() - t0:.1f}s -> {new or 'up to date'}")
                if not new:
                    if manual:
                        self.root.after(0, lambda: self._note(f"Up to date (v{updater.local_version()})"))
                    return
                t0 = time.time()
                if frozen:
                    self.root.after(0, lambda: self._note(f'Downloading v{new}…', 0))
                    updater.mac_apply(new, on_install=lambda: self.root.after(0, lambda: self._note('Installing…', 0)))
                else:
                    self.root.after(0, lambda: self._note(f"Updating to v{new}…", 0))
                    updater.install(new)
                updater.log(f"install v{new} {time.time() - t0:.1f}s")
                self.root.after(0, self._restart)
            except Exception as e:  # network down, GitHub busy, files locked…
                msg = str(e) or e.__class__.__name__
                updater.log(f'update failed: {msg}')
                if frozen and new:
                    self.root.after(0, lambda: self._offer_download(new, msg))
                elif manual:
                    self.root.after(0, lambda: self._note(f"Update failed: {msg[:40]}", 10000))
            finally:
                self._updating = False
        threading.Thread(target=work, daemon=True).start()

    def _restart(self):
        try:
            updater.log("restarting")
            # The child waits for our lock and port; a failed spawn leaves this dashboard alive.
            updater.restart(urlparse(self.url).port or 80)
        except OSError:
            self._note("Update ready. Restart to apply", 15000)
            return
        self.quit()

    def quit(self):
        self.engine.stop()
        self._icon_pool.shutdown(wait=False)
        if self._menu_bar is not None:
            self._menu_bar.remove()
        self.root.destroy()

    # ------------------------------------------------------------------ data
    @staticmethod
    def _accounts(lim):
        """[(plan, windows, fetched_at)] for one tool, most recently used account first."""
        if lim.get("accounts"):
            return [(a.get("plan"), a["windows"], a.get("fetched_at")) for a in lim["accounts"]]
        if lim.get("windows"):
            return [(lim.get("plan"), lim["windows"], lim.get("fetched_at"))]
        return []

    def _most_used_window(self, lim):
        """The most-used quota window of the most recently used account."""
        accts = self._accounts(lim)
        if not accts:
            return None
        wins = accts[0][1]
        # The tightest applicable quota limits use, even if 5h is still available.
        return max(wins, key=lambda w: float(w.get('used_percent') or 0)) if wins else None

    def _pace_bar(self, parent, src, w, used):
        """Remaining-quota bar with a white line at the share of time still left in the window:
        a bar shorter than the line is burning faster than the clock."""
        width, height = 240, 10
        cv = tk.Canvas(parent, width=width, height=height, bg=C["tip"], highlightthickness=0)
        cv.pack(anchor="w", pady=(2, 0))
        y0, y1 = 3, height - 3
        cv.create_rectangle(0, y0, width, y1, fill=C["track"], outline="")
        left = max(0.0, min(1.0, (100 - used) / 100))
        if left > 0:
            cv.create_rectangle(0, y0, max(2, width * left), y1, fill=ring_color(src, used), outline="")
        pace = pace_left(w)
        if pace is not None:
            x = round(width * pace)
            cv.create_rectangle(x - 1, 0, x + 1, height, fill=C["ink"], outline="")

    @staticmethod
    def _tip_windows(src, wins):
        if src not in ('antigravity', 'gemini') or not wins:
            return wins
        tightest = max(wins, key=lambda w: float(w.get('used_percent') or 0))
        return [dict(tightest, label='Lowest remaining')]

    def _visible_limits(self, limits):
        names = sources.names()
        registered = set(names)
        # An API balance can be connected before the first model appears in local logs.
        for src, lim in limits.items():
            if balance_text(lim):
                names.setdefault(src, sources.display_name(src))
        for src, name in names.items():
            lim = limits.get(src) or {}
            selected = src in self.show or (src not in registered and
                self.cfg.get('sources', {}).get(src, True))
            if selected and (connected(lim) or needs_signin(src, lim) or balance_text(lim)):
                yield src, name, lim

    def _notify_sources(self, snap):
        new = [key for key in snap.get('new_sources', []) if key not in self._noted_sources]
        if new:
            self._noted_sources.update(new)
            self._note('New AI detected: ' + ', '.join(sources.display_name(key) for key in new), 10000)

    # ------------------------------------------------------------------ draw
    def _tick(self):
        snap = self.engine.snapshot
        cfg = paths.load_config()
        old, new = self.cfg.get('widget', {}), cfg.get('widget', {})
        if any(old.get(key) != new.get(key) for key in ('font', 'number_font', 'topmost', 'opacity')):
            global FONT, NUM_FONT
            FONT, NUM_FONT = pick_fonts(self.root, new.get('font'), new.get('number_font'))
            self.menu.configure(font=(FONT, 9))
            self.status.configure(font=(FONT, 9))
            self.root.attributes('-topmost', bool(new.get('topmost', True)))
            self._top.set(bool(new.get('topmost', True)))
            self.root.attributes('-alpha', float(new.get('opacity', .96)))
            self._last_draw = -1
        self.cfg = cfg
        if MAC and old.get("mac_display") != new.get("mac_display"):
            self._mac_display(new.get("mac_display"))
        selected = tuple(enabled(cfg))
        if selected != self._source_selection:
            self._source_selection = selected
            self.show = list(selected)
            self._last_draw = -1
        minute = int(time.time() // 60)
        if snap.get("updated", 0) != self._last_draw or minute != self._last_min:
            self._draw()
        self.root.after(1000, self._tick)

    def _ring(self, frac, color):
        key = (round(frac * 100), color)
        if key not in self._rings:
            data = icon.ring_png(GAUGE, frac, rgb(color), rgb(C["bg"]), rgb(C["track"]))
            self._rings[key] = tk.PhotoImage(data=base64.b64encode(data))
        return self._rings[key]

    def _draw(self):
        snap = self.engine.snapshot
        self._last_draw = snap.get("updated", 0)
        self._last_min = int(time.time() // 60)
        self._notify_sources(snap)
        for w in self.bar.winfo_children():
            w.destroy()
        limits = snap.get("limits") or {}
        self._bind_drag(self.bar)
        self._bind_drag(self.frame)
        if self._fit:
            self._bind_drag(self._shape)

        strut = tk.Frame(self.bar, bg=C["bg"], width=0, height=H - 2)  # holds the bar at taskbar height
        strut.pack(side="left")
        self._bind_drag(strut)
        first = True
        for src, name, lim_src in self._visible_limits(limits):
            if not first:
                sep = tk.Frame(self.bar, bg=C["edge"], width=1, height=H // 2 - 2)
                sep.pack(side="left", padx=GAP)
                self._bind_drag(sep)
            first = False
            balance = balance_text(lim_src)
            if balance and not self._accounts(lim_src):
                label = tk.Label(self.bar, text=f'{name} {balance}', bg=C['bg'],
                                 fg=source_color(src) if lim_src.get('available', True) else C['muted'],
                                 font=(FONT, 10))
                label.pack(side='left')
                self._bind_drag(label)
                continue
            if needs_signin(src, lim_src) and not connected(lim_src):
                parts = [tk.Label(self.bar, image=self._ring(0, C["track"]), bg=C["bg"]),
                         tk.Label(self.bar, text=short_name(src), bg=C["bg"], fg=C["ink2"], font=(FONT, 10)),
                         tk.Label(self.bar, text="Sign in", bg=C["bg"], fg=C["ink"], cursor="hand2",
                                  font=(FONT, 10, "underline"))]
                parts[0].pack(side="left")
                parts[1].pack(side="left", padx=(6, 4))
                parts[2].pack(side="left")
                for p in parts[:2]:
                    self._bind_drag(p)
                parts[2].bind("<Button-1>", lambda e: self.sign_in_claude())
                continue
            w = self._most_used_window(limits.get(src) or {})
            used = float(w["used_percent"]) if w else None
            if used is None:
                ring = self._ring(0, C["track"])
            else:
                ring = self._ring((100 - used) / 100, ring_color(src, used))
            gauge = tk.Canvas(self.bar, width=GAUGE, height=GAUGE, bg=C["bg"], highlightthickness=0)
            gauge.create_image(GAUGE // 2, GAUGE // 2, image=ring)
            letter = window_letter(w) if used is not None else ""
            if letter:
                gauge.create_text(GAUGE / 2, GAUGE / 2, text=letter, fill=ring_color(src, used),
                                  font=(NUM_FONT, -8 if MAC else -10, "bold"))
            parts = [gauge,
                     tk.Label(self.bar, text=short_name(src), bg=C["bg"], fg=C["ink2"], font=(FONT, 10)),
                     tk.Label(self.bar, text="—" if used is None else f"{100 - used:.0f}%", bg=C["bg"],
                              fg=C["muted"] if used is None else num_color(used), font=(NUM_FONT, 11, "bold"))]
            parts[0].pack(side="left", pady=(0, 0))
            parts[1].pack(side="left", padx=(6, 4))
            parts[2].pack(side="left")
            for p in parts:
                self._bind_drag(p)
        if self._fit:
            self._fit()
        self.root.update_idletasks()
        width = self.root.winfo_reqwidth()
        if self.root.winfo_x() + width > self.root.winfo_screenwidth():
            self.root.geometry(f'+{max(0, self.root.winfo_screenwidth() - width)}+{self.root.winfo_y()}')
        self._taskbar_status(limits)
        self._update_menu_bar()
        if self.tip is not None:
            self._fill_tip()

    # --------------------------------------------------------------- tooltip
    def _hover_in(self, e):
        if self._tip_job is None and self.tip is None:
            self._tip_job = self.root.after(450, self._show_tip)

    def _hover_out(self, e):
        # Enter/Leave fire when moving between child widgets; only hide once the pointer is really out
        self.root.after(60, self._maybe_hide)

    def _poll_hover(self):
        if self._hidden:
            self.root.after(500, self._poll_hover)
            return
        px, py = self.root.winfo_pointerxy()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        inside = x <= px < x + self.root.winfo_width() and y <= py < y + self.root.winfo_height()
        if inside:
            self._hover_in(None)
        elif self.tip is not None or self._tip_job is not None:
            self._maybe_hide()
        self.root.after(150, self._poll_hover)

    def _maybe_hide(self):
        px, py = self.root.winfo_pointerxy()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        if not (x <= px < x + self.root.winfo_width() and y <= py < y + self.root.winfo_height()):
            if self.tip is not None:
                tx, ty = self.tip.winfo_rootx(), self.tip.winfo_rooty()
                if tx <= px < tx + self.tip.winfo_width() and ty <= py < ty + self.tip.winfo_height():
                    return
            self._hide_tip()

    def _hide_tip(self):
        if self._tip_job is not None:
            self.root.after_cancel(self._tip_job)
            self._tip_job = None
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    def _show_tip(self):
        self._tip_job = None
        if self.root.state() != "normal":
            return
        t = tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=C["tip"])
        self._tip_panel = mac_panel(t, C["tip"], C["edge"]) if MAC else None
        self.tip = t
        t.bind('<Leave>', self._hover_out)
        self._fill_tip()
        Win.round_corners(t, C["edge"], small=True)

    def _fill_tip(self):
        t = self.tip
        host = self._tip_panel[1] if self._tip_panel else t
        for w in host.winfo_children():
            w.destroy()
        box = tk.Frame(host, bg=C["tip"], highlightthickness=0 if self._tip_panel else 1,
                       highlightbackground=C["edge"])
        box.pack(fill="both", expand=True)
        canvas = tk.Canvas(box, bg=C['tip'], highlightthickness=0)
        canvas.pack(side='left', fill='both', expand=True)
        scroll = tk.Scrollbar(box, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        inner = tk.Frame(canvas, bg=C['tip'])
        canvas.create_window((14, 10), window=inner, anchor='nw')
        tk.Frame(inner, bg=C["tip"], width=270, height=0).pack()
        limits = self.engine.snapshot.get("limits") or {}

        def lab(parent, text, fg, size=9, bold=False, font=None, **pack):
            lb = tk.Label(parent, text=text, bg=C["tip"], fg=fg, font=(font or FONT, size, "bold" if bold else "normal"))
            lb.pack(**pack)
            return lb

        first = True
        for src, name, lim in self._visible_limits(limits):
            balance = balance_text(lim)
            if balance and not self._accounts(lim):
                lab(inner, f'{name} {balance}', C['ink'], 9, True, anchor='w',
                    pady=(0 if first else 10, 2))
                first = False
                if not lim.get('available', True):
                    lab(inner, 'Balance unavailable for use', C['muted'], 8, anchor='w')
                if lim.get('status') in STATUS:
                    lab(inner, lim.get('message') or STATUS[lim['status']], C['muted'], 8, anchor='w')
                continue
            if needs_signin(src, lim):
                head = tk.Frame(inner, bg=C["tip"])
                head.pack(fill="x", pady=(0 if first else 10, 2))
                first = False
                lab(head, name, C["ink"], 9, True, side="left")
                lab(inner, "Sign-in ended because Claude Code wasn't used for a while.", C["muted"], 8, anchor="w")
                link = lab(inner, "Sign in to Claude  →", C["ink"], 9, True, anchor="w", pady=(3, 0))
                link.configure(cursor="hand2")
                link.bind("<Button-1>", lambda e: self.sign_in_claude())
                if not connected(lim):
                    continue
            for plan, wins, fetched in self._accounts(lim) or [(None, [], None)]:
                head = tk.Frame(inner, bg=C["tip"])
                head.pack(fill="x", pady=(0 if first else 10, 2))
                first = False
                dot = tk.Canvas(head, width=8, height=8, bg=C["tip"], highlightthickness=0)
                dot.create_oval(0, 0, 7, 7, fill=source_color(src), outline="")
                dot.pack(side="left", pady=(1, 0))
                lab(head, name, C["ink"], 9, True, side="left", padx=(7, 0))
                if plan:
                    tk.Label(head, text=plan, bg=C["pill"], fg=C["ink2"], font=(FONT, 8), padx=6).pack(side="left", padx=(8, 0))
                if not wins:
                    lab(inner, STATUS.get(lim.get("status"), "No data yet"), C["muted"], 9, anchor="w")
                    continue
                for w in self._tip_windows(src, wins):
                    used = float(w["used_percent"])
                    row = tk.Frame(inner, bg=C["tip"])
                    row.pack(fill="x", pady=(3, 0))
                    tk.Label(row, text=wlabel(w["label"]), bg=C["tip"], fg=C["ink2"], font=(FONT, 9),
                             anchor="w").pack(side="left", padx=(0, 10))
                    note = reset_in(w["resets_at"]) if w.get("resets_at") else ("Reset" if w.get("note") else "")
                    lab(row, note, C["muted"], 9, side="left")
                    lab(row, f"{100 - used:.0f}%", num_color(used), 10, True, font=NUM_FONT, side="right")
                    self._pace_bar(inner, src, w, used)
                if src in ('antigravity', 'gemini'):
                    detail = lab(inner, f"{len(wins)} models · View details in dashboard", C['ink2'], 8,
                                 anchor='w', pady=(3, 0))
                    detail.configure(cursor='hand2')
                    detail.bind('<Button-1>', lambda event: self.open_dashboard())
                if src == "codex" and fetched and time.time() - fetched > 3600:
                    hrs = int((time.time() - fetched) // 3600)
                    lab(inner, f"From your last Codex use, {hrs}h ago" if hrs < 48 else
                        f"From your last Codex use, {hrs // 24}d ago", C["muted"], 8, anchor="w", pady=(3, 0))
            if lim.get("status") in ("rate_limited", "offline", "auth", "expired", "error"):
                lab(inner, STATUS[lim["status"]], C["muted"], 8, anchor="w", pady=(3, 0))
            if ends := signin_ends(src, lim):
                link = lab(inner, f"Sign-in ends {ends}. Sign in again  →", C["ink"], 8, anchor="w", pady=(3, 0))
                link.configure(cursor="hand2")
                link.bind("<Button-1>", lambda e: self.sign_in_claude())
        upd = self.engine.snapshot.get("updated")
        lab(inner, f"As of {clock(upd)}" if upd else "Loading…", C["muted"], 8, anchor="w", pady=(10, 0))

        t.update_idletasks()
        tw, th = inner.winfo_reqwidth() + 44, inner.winfo_reqheight() + 20
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        x, y, width, height = tooltip_geometry(
            (rx, ry, self.root.winfo_width(), self.root.winfo_height()), (tw, th), Win.work_area(self.root))
        if height < th:
            scroll.pack(side='right', fill='y')
        canvas.configure(scrollregion=(0, 0, tw, th))
        canvas.bind('<MouseWheel>', lambda event: canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units'))
        for child in inner.winfo_children():
            child.bind('<MouseWheel>', lambda event: canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units'))
        if self._tip_panel:
            self._tip_panel[2](width, height)
        t.geometry(f"{width}x{height}{x:+d}{y:+d}")

    # ------------------------------------------------------- taskbar button
    def _taskbar_status(self, limits):
        """Show the most available tool, after each tool's restrictive quota is applied."""
        parts, best = [], None
        for src, name, lim in self._visible_limits(limits):
            balance = balance_text(lim)
            if balance and not self._accounts(lim):
                parts.append(f'{name} {balance}')
                continue
            if not connected(lim):
                continue
            w = self._most_used_window(lim)
            if not w:
                continue
            used = float(w["used_percent"])
            parts.append(f"{short_name(src)} {max(0, 100 - used):.0f}%")
            if best is None or used < best[0]:
                best = (used, src)
        self.root.title('Token Tracker · ' + ' · '.join(parts) if parts else 'Token Tracker')
        if not self.live_icon:
            return
        key = None if best is None else (max(0, round(100 - best[0])), best[1])
        if key == self._icon_key:
            return
        self._icon_key = key
        if self._icon_job is None:
            self._draw_taskbar_icon(key)

    def _draw_taskbar_icon(self, key):
        self._icon_job = self._icon_pool.submit(icon.taskbar_images, key, Win.ok)

        def apply():
            if not self._icon_job.done():
                self.root.after(30, apply)
                return
            job, self._icon_job = self._icon_job, None
            pngs, ico = job.result()
            if key != self._icon_key:
                self._draw_taskbar_icon(self._icon_key)
                return
            self._icons = [tk.PhotoImage(data=base64.b64encode(png)) for png in pngs]
            if ico is not None:
                (paths.data_dir() / 'taskbar.ico').write_bytes(ico)
            self._restore_icon()

        self.root.after(30, apply)

    def run(self):
        self.root.mainloop()
