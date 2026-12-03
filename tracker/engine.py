"""Background loop: rescan logs and refresh limits; keeps a snapshot for the widget."""
import threading
import time
import traceback

from . import codex_usage, ollama, paths, pricing, sources
from .collectors import scan_all
from .db import DB
from .limits import all_limits


class Engine:
    def __init__(self, db=None):
        self.db = db or DB()
        self.cfg = paths.load_config()
        try:
            sources.load(self.db)  # providers found in earlier runs are listed from the start
        except Exception:
            pass
        self.snapshot = {"limits": {}, "updated": 0, "scan": {}}
        self.lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._codex_lock = threading.Lock()
        self._codex_enabled = False
        self._codex_thread = None
        self._codex_cancel = None

    def refresh(self, force_limits=False):
        with self._refresh_lock:
            return self._refresh(force_limits)

    def _refresh(self, force_limits=False):
        try:
            scan = scan_all(self.db)
        except Exception:
            scan = {"error": traceback.format_exc(limit=2)}
        try:
            new_sources = sources.refresh(self.db)  # a new AI provider in the logs joins the list
        except Exception:
            new_sources = []
        try:
            lim = all_limits(self.db, force=force_limits)
        except Exception:
            lim = {}
        snap = {"limits": lim, "updated": time.time(), "scan": scan,
                "new_sources": new_sources}
        with self.lock:
            self.snapshot = snap
        return snap

    def poke(self):
        self._wake.set()

    def configure_ollama(self, cfg):
        with paths.config_lock():
            if not self._stop.is_set():
                ollama.start(self, cfg)

    def configure_codex_usage(self, cfg):
        with self._codex_lock:
            self._codex_enabled = cfg.get(codex_usage.KEY) is True and not self._stop.is_set()
            if self._codex_enabled:
                self._start_codex_usage()
            elif self._codex_cancel is not None:
                self._codex_cancel.set()

    def _start_codex_usage(self):
        if self._codex_thread is None:
            self._codex_cancel = threading.Event()
            self._codex_thread = threading.Thread(target=self._codex_loop, args=(self._codex_cancel,),
                                                  daemon=True, name="tracker-codex-usage")
            self._codex_thread.start()

    def _codex_loop(self, cancel):
        key = codex_usage.KEY + '_attempted_at'
        try:
            while not cancel.is_set():
                now = time.time()
                last = self.db.get_kv(key)
                delay = min(codex_usage.INTERVAL, last + codex_usage.INTERVAL - now) if last is not None else 0
                if delay > 0:
                    cancel.wait(delay)
                elif not cancel.is_set():
                    self.db.set_kv(key, now)
                    codex_usage.fetch_account(self.db, cancel)
        finally:
            with self._codex_lock:
                self._codex_thread = self._codex_cancel = None
                if cancel.is_set() and self._codex_enabled and not self._stop.is_set():
                    self._start_codex_usage()

    def start(self):
        self.configure_ollama(self.cfg)
        self.configure_codex_usage(self.cfg)
        threading.Thread(target=self._loop, daemon=True, name="tracker-loop").start()

    def stop(self):
        with paths.config_lock():
            self._stop.set()
            ollama.stop()
        self._wake.set()
        with self._codex_lock:
            thread = self._codex_thread
            if thread is not None:
                self._codex_cancel.set()
        if thread is not None:
            thread.join(timeout=3)

    def _loop(self):
        price_thread = None
        price_checked_at = None
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception:
                pass  # never let one bad round stop scanning for good
            try:
                now = time.time()
                if ((price_checked_at is None or now - price_checked_at >= 3600)
                        and (price_thread is None or not price_thread.is_alive())):
                    price_thread = threading.Thread(target=pricing.refresh, args=(self.db,),
                                                    daemon=True, name="tracker-prices")
                    price_thread.start()
                    price_checked_at = now
            except Exception:
                pass
            try:
                from . import ranking
                ranking.sync(self.db, self.snapshot.get("limits"))
            except Exception:
                pass  # offline or server not set up: try again next round
            self._wake.wait(self.cfg.get("scan_interval_sec", 60))
            self._wake.clear()
