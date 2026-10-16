"""Neuheiten: neue Musik der Künstler aus deinen Lieblingssongs und neue Folgen deiner Podcasts.

Läuft im Hintergrund und fragt Spotify bewusst langsam ab (eine Anfrage alle paar Sekunden),
weil eigene Spotify-Apps nur ein begrenztes Kontingent haben.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from datetime import date, timedelta

log = logging.getLogger(__name__)
DAY = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS lib_artists(
  artist_id TEXT PRIMARY KEY, name TEXT, liked INTEGER DEFAULT 0, followed INTEGER DEFAULT 0,
  history INTEGER DEFAULT 0, last_scan REAL
);
CREATE TABLE IF NOT EXISTS releases(
  album_id TEXT PRIMARY KEY, uri TEXT, name TEXT, album_type TEXT, release_date TEXT, total_tracks INTEGER,
  image TEXT, artists TEXT, artist_id TEXT, first_seen REAL
);
CREATE INDEX IF NOT EXISTS releases_date ON releases(release_date);
CREATE TABLE IF NOT EXISTS release_tracks(album_id TEXT, pos INTEGER, uri TEXT, name TEXT, PRIMARY KEY(album_id, pos));
CREATE TABLE IF NOT EXISTS shows(show_id TEXT PRIMARY KEY, uri TEXT, name TEXT, image TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS new_episodes(
  episode_id TEXT PRIMARY KEY, show_id TEXT, show_name TEXT, uri TEXT, name TEXT, release_date TEXT,
  duration_ms INTEGER, image TEXT, resume_ms INTEGER, fully_played INTEGER, description TEXT, first_seen REAL
);
"""


def _date(s: str, precision: str = "day") -> str:
    """Spotify liefert manchmal nur '2026' oder '2026-10' – auf einen Tag ergänzen."""
    if precision == "year" or len(s) == 4:
        return f"{s[:4]}-01-01"
    if precision == "month" or len(s) == 7:
        return f"{s[:7]}-01"
    return s[:10]


class ReleaseWatcher(threading.Thread):
    # Spotify zählt jede Anfrage gegen ein Tageskontingent – darum großzügige Abstände.
    # Zusätzlich drosselt SpotifyClient alle Hintergrund-Anfragen (background_per_hour).
    LIBRARY_EVERY = 3 * 86400     # Lieblingssongs / gefolgte Künstler neu einlesen
    SHOWS_EVERY = 12 * 3600       # Podcasts auf neue Folgen prüfen
    ARTIST_EVERY = 7 * 86400      # jeden Künstler etwa einmal pro Woche prüfen
    KEEP_DAYS = 365

    def __init__(self, hist, sp, cfg: dict, interval: float = 4.0):
        super().__init__(name="releases", daemon=True)
        self.h, self.sp, self.cfg, self.interval = hist, sp, cfg, interval
        with hist.lock, hist.db:
            hist.db.executescript(SCHEMA)
        self.busy = ""             # was gerade passiert (für die Webapp)
        self.kick = threading.Event()

    @property
    def c(self) -> dict:
        return self.cfg["releases"]

    # ------------------------------------------------------------ Ablauf
    def run(self) -> None:
        time.sleep(30)
        while True:
            did = False
            try:
                if self.c["enabled"]:
                    did = self.step()
            except Exception as e:
                self.busy = ""
                until = getattr(e, "until", None)
                if until:      # Spotify-Pause (Kontingent): bis dahin gar nicht erst fragen
                    self.busy = "Pause – Spotify-Limit erreicht"
                    time.sleep(max(60, until - time.time()) + 30)
                    self.busy = ""
                else:
                    log.warning("Neuheiten: %s", e)
                    time.sleep(60)
            self.kick.wait(self.interval if did else 120)
            self.kick.clear()

    def refresh_now(self) -> None:
        self.h.set("rel_library_at", 0)
        self.h.set("rel_shows_at", 0)
        self.kick.set()

    def step(self) -> bool:
        now = time.time()
        if now - (self.h.get("rel_library_at") or 0) > self.LIBRARY_EVERY:
            self.sync_library()
            self.h.set("rel_library_at", time.time())
            return True
        if now - (self.h.get("rel_shows_at") or 0) > self.SHOWS_EVERY:
            self.sync_shows()
            self.h.set("rel_shows_at", time.time())
            return True
        due = self.h.query(
            f"SELECT artist_id, name FROM lib_artists WHERE ({self._active_sql()}) "
            "AND (last_scan IS NULL OR last_scan < ?) ORDER BY last_scan IS NOT NULL, last_scan, liked DESC LIMIT 1",
            (now - self.ARTIST_EVERY,))
        if not due:
            self.busy = ""
            return False
        self.scan_artist(due[0]["artist_id"], due[0]["name"])
        return True

    def _active_sql(self) -> str:
        c, parts = self.c, []
        if c["use_liked"]:
            parts.append(f"liked >= {max(1, int(c['min_liked']))}")
        if c["use_followed"]:
            parts.append("followed = 1")
        if c["use_history"]:
            parts.append("history = 1")
        return " OR ".join(parts) or "0"

    # ------------------------------------------------------------ Bibliothek
    def sync_library(self) -> None:
        counts: Counter[str] = Counter()
        names: dict[str, str] = {}
        if self.c["use_liked"]:
            offset, total = 0, None
            while total is None or offset < total:
                self.busy = f"Lieblingssongs lesen ({offset}{f' von {total}' if total else ''})"
                items, total = self.sp.saved_tracks_page(offset)
                if not items:
                    break
                for it in items:
                    arts = it["artists"] if self.c["include_features"] else it["artists"][:1]
                    for aid, name in arts:
                        if aid:
                            counts[aid] += 1
                            names[aid] = name
                offset += len(items)
                time.sleep(self.interval / 2)
        followed = []
        if self.c["use_followed"]:
            self.busy = "Gefolgte Künstler lesen"
            followed = self.sp.followed_artists()
            names.update(dict(followed))
        # meistgehörte Künstler der letzten 90 Tage (aus dem eigenen Verlauf)
        hist = [r["spotify_id"] for r in self.h.query(
            "SELECT a.spotify_id FROM plays p JOIN artists a ON a.name_key = LOWER(p.artist) "
            "WHERE p.kind='track' AND p.started_at > ? AND a.spotify_id IS NOT NULL "
            "GROUP BY a.spotify_id ORDER BY SUM(p.listened_ms) DESC LIMIT 30", (time.time() - 90 * DAY,))]
        for r in self.h.query("SELECT spotify_id, name FROM artists WHERE spotify_id IN (%s)" % ",".join("?" * len(hist)),
                              hist) if hist else []:
            names.setdefault(r["spotify_id"], r["name"])
        with self.h.lock, self.h.db:
            self.h.db.execute("UPDATE lib_artists SET liked = 0, followed = 0, history = 0")
            for aid, name in names.items():
                self.h.db.execute(
                    "INSERT INTO lib_artists(artist_id, name, liked, followed, history) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(artist_id) DO UPDATE SET name=excluded.name, liked=excluded.liked, "
                    "followed=excluded.followed, history=excluded.history",
                    (aid, name, counts.get(aid, 0), int(aid in dict(followed)), int(aid in hist)))
        log.info("Neuheiten: %d Künstler aus Lieblingssongs, %d gefolgt, %d aus dem Verlauf",
                 sum(1 for v in counts.values() if v), len(followed), len(hist))

    def scan_artist(self, artist_id: str, name: str) -> None:
        self.busy = f"Prüfe {name}"
        now = time.time()
        cutoff = (date.today() - timedelta(days=self.KEEP_DAYS)).isoformat()
        recent = (date.today() - timedelta(days=45)).isoformat()
        rels = self.sp.artist_releases(artist_id)
        need_tracks = []
        with self.h.lock, self.h.db:
            for r in rels:
                d = _date(r["release_date"], r["precision"])
                if d < cutoff:
                    continue
                self.h.db.execute(
                    "INSERT INTO releases(album_id, uri, name, album_type, release_date, total_tracks, image, artists,"
                    " artist_id, first_seen) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(album_id) DO UPDATE SET"
                    " image=excluded.image, name=excluded.name",
                    (r["id"], r["uri"], r["name"], r["album_type"], d, r["total_tracks"], r["image"],
                     ", ".join(r["artists"]), artist_id, now))
                if d >= recent and not self.h.db.execute("SELECT 1 FROM release_tracks WHERE album_id=? LIMIT 1",
                                                         (r["id"],)).fetchone():
                    need_tracks.append(r["id"])
            self.h.db.execute("UPDATE lib_artists SET last_scan=? WHERE artist_id=?", (now, artist_id))
        for album_id in need_tracks[:3]:   # Songs neuer Releases für die Playlist "Neuheiten"
            time.sleep(self.interval / 2)
            tracks = self.sp.album_tracks(album_id, 10)
            with self.h.lock, self.h.db:
                self.h.db.executemany("INSERT OR IGNORE INTO release_tracks(album_id, pos, uri, name) VALUES(?,?,?,?)",
                                      [(album_id, i, t["uri"], t["name"]) for i, t in enumerate(tracks)])

    def sync_shows(self) -> None:
        self.busy = "Podcasts lesen"
        shows = self.sp.saved_shows()
        with self.h.lock, self.h.db:
            self.h.db.execute("UPDATE shows SET active = 0")
            for sh in shows:
                self.h.db.execute("INSERT INTO shows(show_id, uri, name, image, active) VALUES(?,?,?,?,1) "
                                  "ON CONFLICT(show_id) DO UPDATE SET name=excluded.name, image=excluded.image, active=1",
                                  (sh["id"], sh["uri"], sh["name"], sh["image"]))
        cutoff = (date.today() - timedelta(days=60)).isoformat()
        now = time.time()
        for sh in shows:
            self.busy = f"Neue Folgen: {sh['name']}"
            time.sleep(self.interval / 2)
            eps = self.sp.show_episodes(sh["id"], 10)
            with self.h.lock, self.h.db:
                for e in eps:
                    d = _date(e["release_date"])
                    if d < cutoff:
                        continue
                    self.h.db.execute(
                        "INSERT INTO new_episodes(episode_id, show_id, show_name, uri, name, release_date, duration_ms,"
                        " image, resume_ms, fully_played, description, first_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(episode_id) DO UPDATE SET resume_ms=excluded.resume_ms,"
                        " fully_played=excluded.fully_played, image=excluded.image",
                        (e["id"], sh["id"], sh["name"], e["uri"], e["name"], d, e["duration_ms"], e["image"] or sh["image"],
                         e["resume_ms"], int(e["fully_played"]), e["description"], now))
        log.info("Neuheiten: %d Podcasts geprüft", len(shows))
        self.busy = ""

    # ------------------------------------------------------------ Abfragen
    def overview(self, days: int = 30, kind: str = "all", seen: float | None = None) -> dict:
        since = (date.today() - timedelta(days=days)).isoformat()
        if seen is None:      # die Seite übergibt den Stand vom Öffnen, damit "Neu" beim Filtern bleibt
            seen = self.h.get("neu_seen_at") or 0
        sql = "SELECT * FROM releases WHERE release_date >= ?"
        args: list = [since]
        if kind == "album":
            sql += " AND album_type = 'album'"
        elif kind == "single":
            sql += " AND album_type <> 'album'"
        rel = [dict(r, new=r["first_seen"] > seen) for r in self.h.query(sql + " ORDER BY release_date DESC, name", args)]
        # Spieldauer der Folgen auch aus dem eigenen Verlauf (falls Spotify keinen Stand liefert)
        eps = []
        for r in self.h.query("SELECT e.*, (SELECT MAX(position_ms) FROM plays p WHERE p.item_key = e.episode_id) AS local_pos "
                              "FROM new_episodes e JOIN shows s ON s.show_id = e.show_id AND s.active = 1 "
                              "WHERE e.release_date >= ? ORDER BY e.release_date DESC, e.show_name", (since,)):
            d = dict(r)
            pos = max(d["resume_ms"] or 0, d.pop("local_pos") or 0)
            d["position_ms"] = pos
            d["finished"] = bool(d["fully_played"]) or (d["duration_ms"] and pos >= d["duration_ms"] - 60_000)
            d["new"] = d["first_seen"] > seen and not d["finished"]
            eps.append(d)
        artists = self.h.query(f"SELECT COUNT(*) AS n, SUM(last_scan > ?) AS scanned FROM lib_artists WHERE {self._active_sql()}",
                               (time.time() - self.ARTIST_EVERY,))[0]
        return dict(releases=rel, episodes=eps, seen_at=seen,
                    status=dict(artists=artists["n"] or 0, scanned=artists["scanned"] or 0, busy=self.busy,
                                library_at=self.h.get("rel_library_at"), shows_at=self.h.get("rel_shows_at"),
                                shows=self.h.query("SELECT COUNT(*) AS n FROM shows WHERE active = 1")[0]["n"]))

    def unseen(self) -> tuple[int, int]:
        """(neue Releases, neue Folgen) seit dem letzten Besuch der Seite – gleiche Logik wie die Seite."""
        o = self.overview(30)
        return sum(r["new"] for r in o["releases"]), sum(e["new"] for e in o["episodes"])

    def mark_seen(self) -> None:
        self.h.set("neu_seen_at", time.time())
