"""Discover Weekly & Release Radar wöchentlich sichern.

Spotify sperrt für neue eigene Apps das Auslesen seiner Algorithmus-Playlists. Zwei Wege funktionieren trotzdem:

1. Automatisch: Der Pi startet die Playlist kurz und stumm auf seinem eigenen Connect-Lautsprecher,
   liest die Warteschlange aus (2 × bis zu 21 Songs) und stellt den vorherigen Zustand wieder her.
   Das passiert nur, wenn gerade nichts läuft (standardmäßig Mo/Fr ab 3:30 Uhr).
2. Nebenbei: Läuft Discover Weekly oder Release Radar auf irgendeinem Gerät, merkt sich der Pi die Songs.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import date, datetime, timedelta

from .core import parse_hm

log = logging.getLogger(__name__)


def usb_audio() -> bool | None:
    """Steckt eine USB-Soundkarte am Pi? None = nicht feststellbar (kein Linux-Audio, Demo)."""
    try:
        cards = open("/proc/asound/cards", encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    return "USB-Audio" in cards

KINDS = {
    "dw": {"name": "Discover Weekly", "weekday": 0},   # erneuert sich montags
    "rr": {"name": "Release Radar", "weekday": 4},     # erneuert sich freitags
}
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS mix_tracks(
  kind TEXT, week TEXT, pos INTEGER, uri TEXT, item_key TEXT, title TEXT, artist TEXT, album TEXT, image TEXT,
  duration_ms INTEGER, source TEXT, PRIMARY KEY(kind, week, uri)
);
CREATE TABLE IF NOT EXISTS mix_weeks(
  kind TEXT, week TEXT, complete INTEGER DEFAULT 0, captured_at REAL, saved_playlist TEXT, PRIMARY KEY(kind, week)
);
"""


def playlist_id(text: str) -> str | None:
    """Akzeptiert Teilen-Link (open.spotify.com/playlist/…), spotify:playlist:… oder die nackte ID."""
    m = re.search(r"playlist[/:]([A-Za-z0-9]{10,40})", text or "") or re.fullmatch(r"\s*([A-Za-z0-9]{16,40})\s*", text or "")
    return m.group(1) if m else None


def week_key(kind: str, d: date | None = None) -> str:
    """Datum der letzten Erneuerung (Montag bzw. Freitag) – das ist die "Woche" des Mixes."""
    d = d or date.today()
    back = (d.weekday() - KINDS[kind]["weekday"]) % 7
    return (d - timedelta(days=back)).isoformat()


def week_label(kind: str, week: str) -> str:
    d = date.fromisoformat(week)
    if kind == "dw":
        return f"KW {d.isocalendar()[1]}, ab {d.day}. {MONTHS[d.month - 1]}"
    return f"vom {d.day}. {MONTHS[d.month - 1]}"


class Mixes:
    def __init__(self, hist, sp, cfg: dict):
        self.h, self.sp, self.cfg = hist, sp, cfg
        self.lock = threading.Lock()
        self.busy = ""
        self.soloist = None          # wird in main.py gesetzt, wenn Soloist läuft
        with hist.lock, hist.db:
            hist.db.executescript(SCHEMA)

    @property
    def c(self) -> dict:
        return self.cfg["mixes"]

    def uri(self, kind: str) -> str | None:
        pid = playlist_id(self.c.get(f"{kind}_url", ""))
        return f"spotify:playlist:{pid}" if pid else None

    # ------------------------------------------------------------ nebenbei mitschreiben
    def record(self, pb) -> None:
        if not pb or pb.kind != "track" or not pb.context_uri or not pb.uri:
            return
        for kind in KINDS:
            if self.uri(kind) == pb.context_uri:
                week = week_key(kind)
                with self.h.lock, self.h.db:
                    n = self.h.db.execute("SELECT COUNT(*) FROM mix_tracks WHERE kind=? AND week=?", (kind, week)).fetchone()[0]
                    self.h.db.execute(
                        "INSERT OR IGNORE INTO mix_tracks(kind, week, pos, uri, item_key, title, artist, album, image,"
                        " duration_ms, source) VALUES(?,?,?,?,?,?,?,?,?,?,'gehört')",
                        (kind, week, 1000 + n, pb.uri, pb.item_id, pb.title, pb.subtitle, pb.album, pb.cover_url,
                         pb.duration_ms))
                    self.h.db.execute("INSERT OR IGNORE INTO mix_weeks(kind, week) VALUES(?,?)", (kind, week))

    # ------------------------------------------------------------ automatisch abrufen
    def _device(self):
        dev = self._find_device()
        if dev or not self.soloist or not self.soloist.wake():
            return dev
        # Soloist ist angemeldet, aber Spotify listet ihn nicht: aufwecken und kurz warten
        for _ in range(4):
            time.sleep(1.5)
            dev = self._find_device()
            if dev:
                log.info("Pi-Lautsprecher nach dem Aufwecken gefunden")
                return dev
        return None

    def _no_device(self) -> str:
        """Möglichst genau sagen, warum der Pi-Lautsprecher fehlt."""
        name = self.c.get("device_name") or "Inklang"
        if usb_audio() is False:
            return ("Keine USB-Soundkarte am Pi gefunden. Sind DAC bzw. Lautsprecher angeschlossen und eingeschaltet? "
                    "Ohne Audioausgang meldet sich der Pi-Lautsprecher nicht bei Spotify.")
        st = self.soloist.status() if self.soloist else None
        if not st or not st.get("connected"):
            return (f"Pi-Lautsprecher „{name}“ läuft nicht. Ist Spotify Connect eingerichtet (setup_connect.sh)? "
                    "Status per SSH: systemctl --user status inklang-soloist")
        if not st.get("logged_in"):
            return (f"Pi-Lautsprecher „{name}“ ist bei Spotify abgemeldet. Wähle ihn einmal in der Spotify-App "
                    "als Lautsprecher aus, dann klappt der Abruf wieder.")
        return (f"Pi-Lautsprecher „{name}“ läuft, taucht bei Spotify aber nicht auf. Wähle ihn einmal in der "
                "Spotify-App als Lautsprecher aus oder versuch es in ein paar Minuten nochmal.")

    def _find_device(self):
        name = (self.c.get("device_name") or "").strip().lower()
        devices = self.sp.devices()
        for d in devices:
            if d.name.strip().lower() == name:
                return d
        # Vor der Umbenennung hieß der Pi-Lautsprecher "Spotify Display" – beide Namen akzeptieren
        for d in devices:
            if d.name.strip().lower() in ("inklang", "spotify display"):
                return d
        return None

    def capture(self, kind: str) -> dict:
        uri = self.uri(kind)
        name = KINDS[kind]["name"]
        if not uri:
            return dict(ok=False, retry=False, reason="no_link", message=f"Link zu {name} fehlt.")
        if not self.lock.acquire(blocking=False):
            return dict(ok=False, retry=True, reason="busy", message="Ein Abruf läuft bereits.")
        try:
            prev = self.sp.playback()
            if prev and prev.is_playing:
                return dict(ok=False, retry=True, reason="playing", message="Gerade läuft Musik, der Abruf würde sie kurz unterbrechen. Der Pi holt es später von selbst nach.")
            dev = self._device()
            if not dev:
                return dict(ok=False, retry=True, reason="no_device", message=self._no_device())
            self.busy = f"{name} wird abgerufen"
            old_vol = dev.volume if dev.volume is not None else 50
            got: list[dict] = []
            try:
                for offset in (0, 20):
                    self.sp.start_context(uri, dev.id, offset=offset)
                    self.sp.pause(dev.id)                      # sofort anhalten
                    if offset == 0:
                        try:
                            self.sp.volume(0, dev.id)          # falls doch etwas anläuft: stumm
                        except Exception:
                            pass
                    time.sleep(1.5)                            # Spotify braucht einen Moment für die Warteschlange
                    part = self.sp.queue_tracks()
                    seen = {t["uri"] for t in got}
                    got += [t for t in part if t["uri"] not in seen]
                    if len(part) < 21:                         # Playlist kürzer als 21 Songs -> fertig
                        break
            finally:
                self._restore(prev, dev, old_vol)
            if len(got) < 5:
                return dict(ok=False, retry=True, reason="no_queue", message="Spotify hat keine Warteschlange geliefert.")
            week = week_key(kind)
            self._store(kind, week, got[:50])
            res = dict(ok=True, retry=False, count=len(got), week=week, message=f"{name}: {len(got)} Songs gesichert.")
            log.info(res["message"])
            if self.c.get("auto_save"):
                try:
                    self.save_playlist(kind, week)
                except Exception as e:
                    log.warning("%s als Playlist sichern: %s", name, e)
            return res
        except Exception as e:
            log.warning("%s abrufen: %s", name, e)
            return dict(ok=False, retry=True, reason="limit" if getattr(e, "until", None) else "error",
                        message=f"{getattr(e, 'msg', None) or e}")
        finally:
            self.busy = ""
            self.lock.release()

    def _restore(self, prev, dev, vol: int) -> None:
        """Vorherigen Zustand wiederherstellen: gleicher Titel, gleiche Stelle, pausiert, alte Lautstärke."""
        try:
            self.sp.pause(dev.id)
        except Exception:
            pass
        try:
            if prev and prev.uri:
                if prev.context_uri and prev.kind == "track":
                    self.sp.start_context(prev.context_uri, dev.id, offset=prev.uri, position_ms=prev.progress_ms)
                else:
                    self.sp.start(prev.uri, prev.progress_ms, dev.id)
                self.sp.pause(dev.id)
                # Zurück auf das Gerät, auf dem vorher pausiert war (falls es noch erreichbar ist)
                if prev.device_id and prev.device_id != dev.id and any(d.id == prev.device_id for d in self.sp.devices()):
                    self.sp.transfer(prev.device_id, play=False)
        except Exception as e:
            log.info("Vorheriger Zustand nicht ganz wiederhergestellt: %s", e)
        try:
            self.sp.volume(vol, dev.id)
        except Exception:
            pass

    def _store(self, kind: str, week: str, tracks: list[dict]) -> None:
        with self.h.lock, self.h.db:
            self.h.db.execute("DELETE FROM mix_tracks WHERE kind=? AND week=? AND source='auto'", (kind, week))
            for i, t in enumerate(tracks):
                self.h.db.execute(
                    "INSERT INTO mix_tracks(kind, week, pos, uri, item_key, title, artist, album, image, duration_ms, source)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,'auto') ON CONFLICT(kind, week, uri) DO UPDATE SET pos=excluded.pos,"
                    " source='auto', image=COALESCE(excluded.image, image)",
                    (kind, week, i, t["uri"], t["id"] or t["uri"].split(":")[-1], t["title"], t["artist"], t["album"],
                     t["image"], t["duration_ms"]))
            self.h.db.execute("INSERT INTO mix_weeks(kind, week, complete, captured_at) VALUES(?,?,?,?) ON CONFLICT(kind, week)"
                              " DO UPDATE SET complete=excluded.complete, captured_at=excluded.captured_at",
                              (kind, week, int(len(tracks) >= 20), time.time()))

    def due(self, kind: str, now: datetime) -> bool:
        if not self.c.get("auto_capture") or not self.uri(kind):
            return False
        week = week_key(kind, now.date())
        refresh = datetime.combine(date.fromisoformat(week), parse_hm(self.c.get("capture_time", "03:30")))
        if now < refresh:
            return False
        r = self.h.query("SELECT complete FROM mix_weeks WHERE kind=? AND week=?", (kind, week))
        if r and r[0]["complete"]:
            return False
        last = self.h.get(f"mix_try_{kind}") or 0
        return time.time() - last > 3600       # höchstens einmal pro Stunde versuchen

    def run_due(self, now: datetime) -> None:
        for kind in KINDS:
            if self.due(kind, now):
                self.h.set(f"mix_try_{kind}", time.time())
                res = self.capture(kind)
                self.h.set(f"mix_last_{kind}", dict(res, time=time.time()))

    def status(self, now: datetime | None = None) -> list[tuple[str, bool]]:
        """Ergebnis des letzten Abrufs für den Leerlauf-Bildschirm – sichtbar ab dem Abruf bis zum
        nächsten Tag 12 Uhr mittags. [(Text, geklappt), …], neuester zuerst."""
        now = now or datetime.now()
        out = []
        for kind, k in KINDS.items():
            res = self.h.get(f"mix_last_{kind}")
            if not isinstance(res, dict) or not res.get("time"):
                continue
            at = datetime.fromtimestamp(res["time"])
            if now >= datetime.combine(at.date() + timedelta(days=1), datetime.min.time()).replace(hour=12):
                continue
            if res.get("ok"):
                text = f"✓ {k['name']} gesichert" + (f" ({res['count']} Songs)" if res.get("count") else "")
            elif res.get("reason") == "no_link":
                text = f"✗ {k['name']}: Link fehlt"
            else:
                text = f"✗ {k['name']} nicht gesichert"
            out.append((res["time"], text, bool(res.get("ok"))))
        return [(t, ok) for _, t, ok in sorted(out, reverse=True)]

    # ------------------------------------------------------------ anzeigen & sichern
    def weeks(self, kind: str) -> list[dict]:
        return [dict(week=r["week"], label=week_label(kind, r["week"]), count=r["n"], complete=bool(r["complete"]),
                     saved=r["saved_playlist"])
                for r in self.h.query("SELECT w.week, w.complete, w.saved_playlist, COUNT(t.uri) AS n FROM mix_weeks w "
                                      "LEFT JOIN mix_tracks t ON t.kind = w.kind AND t.week = w.week WHERE w.kind=? "
                                      "GROUP BY w.week ORDER BY w.week DESC", (kind,)) if r["n"]]

    def snapshot(self, kind: str, week: str | None = None) -> dict:
        week = week or week_key(kind)
        rows = self.h.query(
            "SELECT t.*, (SELECT COUNT(*) FROM plays p WHERE p.item_key = t.item_key AND p.listened_ms >= 30000) AS heard "
            "FROM mix_tracks t WHERE t.kind=? AND t.week=? ORDER BY t.pos", (kind, week))
        w = self.h.query("SELECT * FROM mix_weeks WHERE kind=? AND week=?", (kind, week))
        w = dict(w[0]) if w else {}
        return dict(kind=kind, name=KINDS[kind]["name"], week=week, label=week_label(kind, week),
                    current=week == week_key(kind), tracks=[dict(r) for r in rows], complete=bool(w.get("complete")),
                    captured_at=w.get("captured_at"), saved_playlist=w.get("saved_playlist"),
                    uri=self.uri(kind), last=self.h.get(f"mix_last_{kind}"))

    def save_playlist(self, kind: str, week: str) -> dict:
        snap = self.snapshot(kind, week)
        uris = [t["uri"] for t in snap["tracks"]]
        if not uris:
            raise ValueError("Für diese Woche sind keine Songs gesichert.")
        name = f"{snap['name']} {snap['label'].split(',')[0]}" if kind == "dw" else f"{snap['name']} {snap['label']}"
        name = f"{name} {week[:4]}"
        pid = snap["saved_playlist"]
        if pid:
            try:
                self.sp.replace_playlist_items(pid, uris)
            except Exception:
                pid = None
        if not pid:
            pid = self.sp.create_playlist(name, f"Schnappschuss von {snap['name']} ({snap['label']}). "
                                                "Gesichert von Inklang.")
            self.sp.replace_playlist_items(pid, uris)
        self.h.execute("UPDATE mix_weeks SET saved_playlist=? WHERE kind=? AND week=?", (pid, kind, week))
        return dict(playlist_id=pid, name=name, count=len(uris))
