"""Wiedergabe-Verlauf in SQLite: mitschreiben, Lücken füllen, Spotify-Datenexport importieren."""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .model import NowPlaying

log = logging.getLogger(__name__)

MIN_KEEP_MS = 5_000        # kürzer = nur durchgeklickt, wird nicht gespeichert
COUNTED_MS = 30_000        # ab 30 s zählt ein Song als "gehört" (wie bei Spotify)
FINISHED_SLACK_MS = 60_000  # Podcast gilt als fertig, wenn weniger als 1 Min fehlt

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays(
  id INTEGER PRIMARY KEY,
  started_at REAL NOT NULL,      -- Unix-Zeit
  ended_at REAL NOT NULL,
  kind TEXT NOT NULL,            -- track | episode
  item_key TEXT NOT NULL,        -- Spotify-ID oder "titel|künstler" (für Statistik)
  uri TEXT,
  title TEXT NOT NULL,
  artist TEXT,                   -- Hauptkünstler bzw. Podcast-Name
  artists TEXT,                  -- alle Künstler, mit " / " getrennt
  album TEXT,
  duration_ms INTEGER,
  listened_ms INTEGER NOT NULL,
  position_ms INTEGER,           -- Podcast: hier aufgehört
  device TEXT,
  source TEXT NOT NULL           -- live | recent | import
);
CREATE INDEX IF NOT EXISTS plays_started ON plays(started_at);
CREATE INDEX IF NOT EXISTS plays_key ON plays(item_key);
CREATE INDEX IF NOT EXISTS plays_artist ON plays(artist);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS auto_playlists(
  key TEXT PRIMARY KEY, playlist_id TEXT, name TEXT, count INTEGER, updated_at REAL, error TEXT
);
CREATE TABLE IF NOT EXISTS artists(
  name_key TEXT PRIMARY KEY,     -- kleingeschrieben
  name TEXT NOT NULL,
  spotify_id TEXT,
  genres TEXT,                   -- JSON-Liste, NULL = noch nicht nachgeschlagen
  genre_source TEXT,
  fetched_at REAL
);
"""


def item_key(item_id: str | None, title: str, artist: str) -> str:
    if item_id and not item_id.startswith("spotify:local"):
        return item_id.split(":")[-1]
    return f"{title.strip().lower()}|{artist.strip().lower()}"


class History:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")   # schont die SD-Karte
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------ Hilfen
    def query(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def execute(self, sql: str, args=()) -> int:
        with self.lock, self.db:
            return self.db.execute(sql, args).lastrowid

    def get(self, key: str, default=None):
        r = self.query("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(r[0]["value"]) if r else default

    def set(self, key: str, value) -> None:
        self.execute("INSERT INTO kv(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, ensure_ascii=False)))

    def remember_artists(self, artists: list[tuple[str, str]]) -> None:
        with self.lock, self.db:
            for sid, name in artists:
                if not name:
                    continue
                self.db.execute(
                    "INSERT INTO artists(name_key, name, spotify_id) VALUES(?,?,?) "
                    "ON CONFLICT(name_key) DO UPDATE SET spotify_id=COALESCE(artists.spotify_id, excluded.spotify_id)",
                    (name.lower(), name, sid or None))

    def today_ms(self) -> int:
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        r = self.query("SELECT COALESCE(SUM(listened_ms),0) AS ms FROM plays WHERE started_at >= ?", (start,))
        return int(r[0]["ms"])

    def has_play_near(self, key: str, start: float, end: float, slack: float = 120) -> bool:
        r = self.query("SELECT 1 FROM plays WHERE item_key=? AND started_at < ? AND ended_at > ? LIMIT 1",
                       (key, end + slack, start - slack))
        return bool(r)

    # ------------------------------------------- "zuletzt gespielt" (Lücken)
    def backfill_recent(self, items: list[dict]) -> int:
        """Songs, die gespielt wurden, während der Pi aus war (Spotify liefert die letzten 50)."""
        added = 0
        for it in items:
            try:
                ended = datetime.fromisoformat(it["played_at"].replace("Z", "+00:00")).timestamp()
            except Exception:
                continue
            dur = it["duration_ms"] or 180_000
            started = ended - dur / 1000
            artist = it["artists"][0][1] if it["artists"] else ""
            key = item_key(it["item_id"], it["title"], artist)
            if self.has_play_near(key, started, ended):
                continue
            self.remember_artists(it["artists"])
            self.execute(
                "INSERT INTO plays(started_at, ended_at, kind, item_key, uri, title, artist, artists, album,"
                " duration_ms, listened_ms, device, source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (started, ended, "track", key, it["uri"], it["title"], artist,
                 " / ".join(n for _, n in it["artists"]), it["album"], dur, dur, "", "recent"))
            added += 1
        if added:
            log.info("Verlauf: %d Songs aus 'zuletzt gespielt' ergänzt", added)
        return added

    # ------------------------------------------------- Spotify-Datenexport
    def import_files(self, paths: list[Path]) -> dict:
        """Importiert StreamingHistory*.json / Streaming_History_Audio_*.json (auch als ZIP)."""
        rows: list[dict] = []
        for p in paths:
            if zipfile.is_zipfile(p):
                with zipfile.ZipFile(p) as z:
                    for name in z.namelist():
                        base = name.rsplit("/", 1)[-1].lower()
                        if base.endswith(".json") and "streaming" in base and "video" not in base:
                            rows += _parse_export(json.loads(z.read(name)))
            else:
                rows += _parse_export(json.loads(Path(p).read_text(encoding="utf-8")))
        return self._insert_import(rows)

    def _insert_import(self, rows: list[dict]) -> dict:
        rows = [r for r in rows if r["listened_ms"] >= MIN_KEEP_MS]
        if not rows:
            return {"imported": 0, "duplicates": 0, "from": None, "to": None}
        lo, hi = min(r["started_at"] for r in rows), max(r["ended_at"] for r in rows)
        existing: dict[str, list[float]] = {}
        for r in self.query("SELECT item_key, title, artist, started_at FROM plays WHERE started_at BETWEEN ? AND ?",
                            (lo - 600, hi + 600)):
            existing.setdefault(r["item_key"], []).append(r["started_at"])
            existing.setdefault(f"{r['title'].lower()}|{(r['artist'] or '').lower()}", []).append(r["started_at"])
        new, dup = [], 0
        for r in rows:
            k2 = f"{r['title'].lower()}|{r['artist'].lower()}"
            near = existing.get(r["item_key"], []) + existing.get(k2, [])
            if any(abs(s - r["started_at"]) < 120 for s in near):
                dup += 1
                continue
            existing.setdefault(r["item_key"], []).append(r["started_at"])
            new.append(r)
        with self.lock, self.db:
            self.db.executemany(
                "INSERT INTO plays(started_at, ended_at, kind, item_key, uri, title, artist, artists, album,"
                " duration_ms, listened_ms, position_ms, device, source)"
                " VALUES(:started_at,:ended_at,:kind,:item_key,:uri,:title,:artist,:artist,:album,"
                " NULL,:listened_ms,NULL,:device,'import')", new)
            for name in {r["artist"] for r in new if r["kind"] == "track" and r["artist"]}:
                self.db.execute("INSERT OR IGNORE INTO artists(name_key, name) VALUES(?,?)", (name.lower(), name))
        log.info("Import: %d neu, %d schon vorhanden", len(new), dup)
        return {"imported": len(new), "duplicates": dup,
                "from": lo, "to": hi}


def _platform(p: str | None) -> str:
    p = (p or "").lower()
    for needle, name in [("android", "Android"), ("ios", "iPhone"), ("iphone", "iPhone"), ("ipad", "iPad"),
                         ("windows", "Windows"), ("os x", "Mac"), ("osx", "Mac"), ("mac", "Mac"),
                         ("web_player", "Web Player"), ("web player", "Web Player"), ("cast", "Chromecast"),
                         ("sonos", "Sonos"), ("linux", "Linux"), ("tv", "TV"), ("ps4", "PlayStation"),
                         ("ps5", "PlayStation"), ("xbox", "Xbox"), ("alexa", "Alexa"), ("echo", "Alexa")]:
        if needle in p:
            return name
    return (p[:20].strip() or "Unbekannt").title()


def _ts(value: str) -> float:
    """'2024-05-01T12:34:56Z' oder '2024-01-31 22:15' (beides UTC)."""
    value = value.replace("Z", "")
    fmt = "%Y-%m-%dT%H:%M:%S" if "T" in value else "%Y-%m-%d %H:%M"
    return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc).timestamp()


def _parse_export(data) -> list[dict]:
    out = []
    if not isinstance(data, list):
        return out
    for e in data:
        if not isinstance(e, dict):
            continue
        try:
            if "ts" in e:  # "Erweiterter Streamingverlauf"
                ms = int(e.get("ms_played") or 0)
                end = _ts(e["ts"])
                if e.get("master_metadata_track_name"):
                    kind, title = "track", e["master_metadata_track_name"]
                    artist = e.get("master_metadata_album_artist_name") or ""
                    album, uri = e.get("master_metadata_album_album_name") or "", e.get("spotify_track_uri") or ""
                elif e.get("episode_name"):
                    kind, title = "episode", e["episode_name"]
                    artist, album, uri = e.get("episode_show_name") or "", "", e.get("spotify_episode_uri") or ""
                else:
                    continue
                device = _platform(e.get("platform"))
            elif "endTime" in e:  # "Kontodaten" (letztes Jahr)
                ms = int(e.get("msPlayed") or 0)
                end = _ts(e["endTime"])
                if "episodeName" in e:
                    kind, title, artist = "episode", e["episodeName"], e.get("podcastName") or ""
                else:
                    kind, title, artist = "track", e.get("trackName") or "", e.get("artistName") or ""
                album, uri, device = "", "", ""
                if not title or title == "Unknown Track":
                    continue
            else:
                continue
        except Exception:
            continue
        out.append(dict(started_at=end - ms / 1000, ended_at=end, kind=kind, uri=uri or None,
                        item_key=item_key(uri or None, title, artist), title=title, artist=artist,
                        album=album, listened_ms=ms, device=device))
    return out


class Tracker:
    """Wird bei jeder Abfrage der Display-Schleife aufgerufen und schreibt mit."""

    def __init__(self, hist: History, poll_seconds: int):
        self.h = hist
        self.poll = poll_seconds
        self.cur: dict | None = None

    def update(self, pb: NowPlaying | None, now: float | None = None) -> None:
        now = now or time.time()
        if pb is None or pb.kind == "ad" or not pb.title:
            self._close(now, natural_end=False)
            return
        c = self.cur
        if c and c["item_id"] == pb.item_id:
            # Gleicher Titel nochmal von vorn (Wiederholen)?
            if pb.progress_ms + 10_000 < c["position"] and c["position"] > 0.8 * (c["duration"] or 1):
                self._close(now, natural_end=True)
                self._open(pb, now)
                return
            dt_ms = (now - c["seen"]) * 1000
            delta = pb.progress_ms - c["position"]
            if (c["playing"] or pb.is_playing) and delta > 0:
                c["listened"] += int(min(delta, dt_ms + 2000))   # Vorspulen zählt nicht als gehört
            c.update(position=pb.progress_ms, seen=now, playing=pb.is_playing, device=pb.device or c["device"])
            if now - c["written"] >= 60:
                self._write(c)
            return
        self._close(now, natural_end=True)
        self._open(pb, now)

    def _open(self, pb: NowPlaying, now: float) -> None:
        artist = pb.artists[0][1] if pb.artists else pb.subtitle
        # Gerade erst gestartet? Dann zählt der bisherige Fortschritt schon als gehört.
        fresh = pb.progress_ms <= self.poll * 1000 + 5000
        self.cur = dict(
            item_id=pb.item_id, kind=pb.kind, uri=pb.uri, title=pb.title, artist=artist,
            artists=" / ".join(n for _, n in pb.artists) or pb.subtitle, album=pb.album,
            duration=pb.duration_ms, started=now - pb.progress_ms / 1000,
            listened=pb.progress_ms if (fresh and pb.is_playing) else 0, position=pb.progress_ms,
            seen=now, playing=pb.is_playing, device=pb.device, written=0, row=None,
            key=item_key(pb.item_id, pb.title, artist),
        )
        if pb.artists:
            self.h.remember_artists(pb.artists)

    def _close(self, now: float, natural_end: bool) -> None:
        c, self.cur = self.cur, None
        if not c:
            return
        # Ende zwischen zwei Abfragen verpasst -> Rest als gehört rechnen
        rest = (c["duration"] or 0) - c["position"]
        if natural_end and c["playing"] and 0 < rest <= self.poll * 1000 + 5000:
            c["listened"] += rest
            c["position"] = c["duration"]
        if c["listened"] < MIN_KEEP_MS:
            if c["row"]:
                self.h.execute("DELETE FROM plays WHERE id=?", (c["row"],))
            return
        self._write(c)

    def _write(self, c: dict) -> None:
        c["written"] = time.time()
        if c["listened"] < MIN_KEEP_MS:
            return
        ended = c["started"] + max(c["position"], c["listened"]) / 1000
        if c["row"] is None:
            c["row"] = self.h.execute(
                "INSERT INTO plays(started_at, ended_at, kind, item_key, uri, title, artist, artists, album,"
                " duration_ms, listened_ms, position_ms, device, source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'live')",
                (c["started"], ended, c["kind"], c["key"], c["uri"], c["title"], c["artist"], c["artists"],
                 c["album"], c["duration"], c["listened"], c["position"], c["device"]))
        else:
            self.h.execute("UPDATE plays SET ended_at=?, listened_ms=?, position_ms=?, device=? WHERE id=?",
                           (ended, c["listened"], c["position"], c["device"], c["row"]))

    def flush(self) -> None:
        if self.cur:
            self._write(self.cur)
