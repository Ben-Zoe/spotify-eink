"""Zeitplaner: tägliche Playlist-Aktualisierung, monatliches Backup, Temperatur-Verlauf."""
from __future__ import annotations

import collections
import logging
import threading
import time
from datetime import datetime, timedelta

from .core import parse_hm

log = logging.getLogger(__name__)


class Scheduler(threading.Thread):
    def __init__(self, shared, clock=datetime.now):
        super().__init__(name="scheduler", daemon=True)
        self.s, self.clock = shared, clock
        self.temps: collections.deque = collections.deque(maxlen=24 * 60)   # 24 h im Minutentakt
        self._last_temp = 0.0
        self._playlist_retry_checked = False

    def run(self) -> None:
        time.sleep(20)   # nach dem Start erst einmal in Ruhe hochfahren lassen
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Zeitplaner")
            time.sleep(30)

    def tick(self) -> None:
        now = self.clock()
        self._sample_temp()
        h, cfg = self.s.history, self.s.cfg
        if h is None:
            return

        # Playlists: einmal am Tag zur eingestellten Uhrzeit (nachgeholt, wenn der Pi aus war)
        p = cfg["playlists"]
        if self.s.playlists and p["auto_sync"] and p["enabled"]:
            today = now.date().isoformat()
            if h.get("playlists_last_day") != today and now.time() >= parse_hm(p["sync_time"]):
                h.set("playlists_last_day", today)
                res = self.s.playlists.sync()
                log.info("Playlists automatisch aktualisiert: %d ok, %d mit Fehler",
                         sum(r["ok"] for r in res), sum(not r["ok"] for r in res))

        # Wegen Spotify-Sperre ausgefallen? Nach Ablauf nachholen (auch nach einem Neustart)
        if self.s.playlists:
            retry = getattr(self.s.playlists, "retry_at", 0.0)
            if not retry and not self._playlist_retry_checked:
                self._playlist_retry_checked = True
                if self.s.playlists.pending_limit():
                    retry = self.s.playlists.retry_at = time.time() + 300
            if retry and time.time() >= retry:
                self.s.playlists.retry_at = 0.0
                res = self.s.playlists.sync()
                log.info("Playlists nachgeholt: %d ok, %d mit Fehler",
                         sum(r["ok"] for r in res), sum(not r["ok"] for r in res))

        # HTTPS-Zertifikat: einmal am Tag nachsehen, ob die Erneuerung fällig ist (acme.sh entscheidet)
        tls = getattr(self.s, "tls", None)
        if tls and tls.has_cert():
            today = now.date().isoformat()
            if h.get("tls_renew_day") != today and now.hour >= 5:
                h.set("tls_renew_day", today)
                tls.renew()

        # Discover Weekly (Mo) und Release Radar (Fr) sichern, solange gerade nichts läuft
        if getattr(self.s, "mixes", None):
            self.s.mixes.run_due(now)

        # Backup: einmal im Monat am eingestellten Tag; fällig auch, wenn das letzte erfolgreiche > 35 Tage her ist
        b = cfg["backup"]
        if self.s.backup and b["enabled"]:
            month = now.strftime("%Y-%m")
            last_ok = (h.get("backup_last_ok") or {}).get("time") or 0
            last_try = (h.get("backup_last") or {}).get("time") or 0
            due_day = (now.day >= int(b["day"]) and now.time() >= parse_hm(b["time"])
                       and h.get("backup_last_month") != month)
            overdue = last_ok and (time.time() - last_ok) > 35 * 86400
            if (due_day or overdue) and (time.time() - last_try) > 6 * 3600:   # nach Fehler: alle 6 h neu versuchen
                self.s.backup.run("automatisch")   # setzt bei Erfolg backup_last_month

    def next_backup(self) -> str | None:
        b = self.s.cfg["backup"]
        if not b["enabled"]:
            return None
        now, t, day = self.clock(), parse_hm(b["time"]), int(b["day"])
        done = self.s.history is not None and self.s.history.get("backup_last_month") == now.strftime("%Y-%m")
        this_month = now.replace(day=day, hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if not done:
            return "jetzt fällig" if now >= this_month else this_month.strftime("%d.%m.%Y, %H:%M Uhr")
        nxt = (now.replace(day=1) + timedelta(days=32)).replace(day=day, hour=t.hour, minute=t.minute,
                                                                second=0, microsecond=0)
        return nxt.strftime("%d.%m.%Y, %H:%M Uhr")

    def _sample_temp(self) -> None:
        if time.time() - self._last_temp < 60:
            return
        self._last_temp = time.time()
        from .sysinfo import cpu_temp
        t = cpu_temp()
        if t is not None:
            self.temps.append((round(time.time()), t))
        if getattr(self.s, "wlan", None):
            try:
                self.s.wlan.tick()
            except Exception:
                log.debug("WLAN-Messung fehlgeschlagen", exc_info=True)
