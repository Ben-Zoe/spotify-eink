"""Automatische Playlists: werden aus deinem Verlauf berechnet und in deinem Spotify-Konto gepflegt."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from genres import UNKNOWN, main_genre
from history import COUNTED_MS

log = logging.getLogger(__name__)
DAY = 86400
MARK = "Automatisch gepflegt von deinem Spotify-Display."

# Schlüssel, Name, Beschreibung
DEFINITIONS = [
    ("top30", "Top · letzte 30 Tage", "Deine meistgehörten Songs der letzten 30 Tage."),
    ("classics", "Dauerbrenner", "Deine meistgehörten Songs seit Beginn der Aufzeichnung."),
    ("forgotten", "Lange nicht gehört", "Lieblingssongs, die seit über 3 Monaten nicht mehr liefen."),
    ("new", "Neu entdeckt", "Zum ersten Mal in den letzten 60 Tagen gehört und gleich mehrfach gespielt."),
    ("genre", "Genre-Mix", "Deine Top-Songs aus deinem meistgehörten Genre der letzten 90 Tage."),
    ("releases", "Neuheiten", "Neue Songs der Künstler aus deinen Lieblingssongs, die letzten 30 Tage."),
    ("evening", "Feierabend", "Was du in den letzten 90 Tagen abends zwischen 18 und 23 Uhr am meisten gehört hast."),
]


LIMIT_MSG = "Spotify war kurz gesperrt (zu viele Anfragen) – wird automatisch nachgeholt."

class AutoPlaylists:
    def __init__(self, hist, stats, sp, cfg: dict):
        self.h, self.stats, self.sp, self.cfg = hist, stats, sp, cfg
        self.lock = threading.Lock()
        self.retry_at = 0.0   # nach einer Spotify-Sperre: wann der Zeitplaner nachholt

    # ------------------------------------------------------------ Auswahl
    def _top(self, where: str, args: tuple, n: int, having: str = "", order: str = "plays DESC, ms DESC") -> list[dict]:
        return [dict(r) for r in self.h.query(
            f"SELECT item_key, MAX(uri) AS uri, MIN(title) AS title, MIN(artist) AS artist,"
            f" COUNT(CASE WHEN listened_ms >= {COUNTED_MS} THEN 1 END) AS plays, SUM(listened_ms) AS ms,"
            f" MIN(started_at) AS first, MAX(started_at) AS last"
            f" FROM plays WHERE kind='track' AND uri LIKE 'spotify:track:%' {where}"
            f" GROUP BY item_key HAVING plays > 0 {having} ORDER BY {order} LIMIT ?", (*args, n))]

    def _genre_tracks(self, n: int) -> tuple[str | None, list[dict]]:
        since = time.time() - 90 * DAY
        rows = self.h.query("SELECT name_key, genres FROM artists WHERE genres IS NOT NULL")
        import json
        genre_of = {r["name_key"]: main_genre(json.loads(r["genres"])) for r in rows}
        ms: dict[str, int] = {}
        for r in self.h.query("SELECT LOWER(artist) AS a, SUM(listened_ms) AS ms FROM plays WHERE kind='track'"
                              " AND started_at >= ? GROUP BY a", (since,)):
            g = genre_of.get(r["a"])
            if g and g not in (UNKNOWN, "Sonstiges"):
                ms[g] = ms.get(g, 0) + r["ms"]
        if not ms:
            return None, []
        top = max(ms, key=ms.get)
        cands = self._top("AND started_at >= ?", (since,), 1000)
        return top, [t for t in cands if genre_of.get((t["artist"] or "").lower()) == top][:n]

    def _new_release_tracks(self, n: int) -> list[dict]:
        """Singles/EPs komplett (max. 4 Songs), von Alben die ersten 2 – neueste zuerst."""
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * DAY))
        try:
            rows = self.h.query(
                "SELECT t.uri, t.name AS title, r.artists AS artist, r.album_type, t.pos, r.release_date FROM release_tracks t "
                "JOIN releases r ON r.album_id = t.album_id WHERE r.release_date >= ? "
                "AND t.pos < CASE WHEN r.album_type = 'album' THEN 2 ELSE 4 END "
                "ORDER BY r.release_date DESC, r.album_id, t.pos", (since,))
        except Exception:      # Tabellen gibt es erst, wenn die Neuheiten-Suche einmal lief
            return []
        out, seen = [], set()
        for r in rows:
            if r["uri"] not in seen:
                seen.add(r["uri"])
                out.append(dict(uri=r["uri"], title=r["title"], artist=r["artist"], plays=0))
        return out[:n]

    def tracks(self, key: str, n: int | None = None) -> tuple[str, list[dict]]:
        """(Name, Songs) für eine Definition."""
        n = n or int(self.cfg["playlists"]["size"])
        name = dict((k, nm) for k, nm, _ in DEFINITIONS)[key]
        now = time.time()
        if key == "top30":
            return name, self._top("AND started_at >= ?", (now - 30 * DAY,), n)
        if key == "classics":
            return name, self._top("", (), n)
        if key == "forgotten":
            return name, self._top("", (), n, having=f"AND plays >= 5 AND last < {now - 90 * DAY}")
        if key == "new":
            return name, self._top("", (), n, having=f"AND plays >= 2 AND first >= {now - 60 * DAY}")
        if key == "evening":
            return name, self._top("AND started_at >= ? AND CAST(strftime('%H', started_at, 'unixepoch', 'localtime')"
                                   " AS INT) BETWEEN 18 AND 22", (now - 90 * DAY,), n)
        if key == "releases":
            return name, self._new_release_tracks(n)
        if key == "genre":
            g, t = self._genre_tracks(n)
            return (f"Genre-Mix: {g}" if g else name), t
        raise KeyError(key)

    # ------------------------------------------------------------ Status
    def status(self) -> list[dict]:
        enabled = set(self.cfg["playlists"]["enabled"])
        rows = {r["key"]: dict(r) for r in self.h.query("SELECT * FROM auto_playlists")}
        out = []
        for key, name, desc in DEFINITIONS:
            r = rows.get(key, {})
            try:
                nm, tr = self.tracks(key)
            except Exception:
                nm, tr = name, []
            err = r.get("error")
            if err and err.startswith("Spotify-Limit erreicht"):     # alter Text mit Uhrzeit (vor 1.0.0-beta.2)
                err = LIMIT_MSG
            out.append(dict(key=key, name=nm, description=desc, enabled=key in enabled,
                            playlist_id=r.get("playlist_id"), count=r.get("count"), updated_at=r.get("updated_at"),
                            error=err, available=len(tr),
                            preview=[dict(title=t["title"], artist=t["artist"], plays=t["plays"]) for t in tr[:5]]))
        return out

    # ------------------------------------------------------------ Abgleich
    def sync(self, keys: list[str] | None = None) -> list[dict]:
        keys = keys or list(self.cfg["playlists"]["enabled"])
        results = []
        self.retry_at = 0.0
        with self.lock:
            for i, key in enumerate(keys):
                try:
                    results.append(self._sync_one(key))
                except Exception as e:
                    until = getattr(e, "until", None)
                    if until:
                        # Spotify-Sperre: kein Grund, die übrigen auch noch zu versuchen. Der Zeitplaner
                        # holt alles nach, sobald die Sperre vorbei ist – darum ohne Uhrzeit im Text.
                        self.retry_at = until + 120
                        log.info("Playlists: Spotify-Sperre, wird nach %s nachgeholt",
                                 time.strftime("%H:%M", time.localtime(self.retry_at)))
                        for k in keys[i:]:
                            self._save(k, None, None, None, LIMIT_MSG)
                            results.append(dict(key=k, ok=False, error=LIMIT_MSG, retry_at=self.retry_at))
                        break
                    log.warning("Playlist %s: %s", key, e)
                    self._save(key, None, None, None, str(getattr(e, "msg", None) or e))
                    results.append(dict(key=key, ok=False, error=str(getattr(e, "msg", None) or e)))
        return results

    def pending_limit(self) -> bool:
        """Steht noch irgendwo ein Fehler wegen einer Spotify-Sperre (auch aus älteren Versionen)?"""
        return bool(self.h.query("SELECT 1 FROM auto_playlists WHERE error = ? OR error LIKE 'Spotify-Limit erreicht%' LIMIT 1",
                                 (LIMIT_MSG,)))

    def _save(self, key, pid, name, count, error=None):
        old = self.h.query("SELECT * FROM auto_playlists WHERE key=?", (key,))
        old = dict(old[0]) if old else {}
        self.h.execute(
            "INSERT INTO auto_playlists(key, playlist_id, name, count, updated_at, error) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET playlist_id=excluded.playlist_id, name=excluded.name, "
            "count=excluded.count, updated_at=excluded.updated_at, error=excluded.error",
            (key, pid or old.get("playlist_id"), name or old.get("name"), count if count is not None else old.get("count"),
             time.time() if error is None else old.get("updated_at"), error))

    def _sync_one(self, key: str) -> dict:
        name, tracks = self.tracks(key)
        desc = dict((k, d) for k, _, d in DEFINITIONS)[key]
        if not tracks:
            msg = "Noch zu wenig Daten für diese Playlist."
            self._save(key, None, None, None, msg)
            return dict(key=key, ok=False, error=msg)
        uris = [t["uri"] for t in tracks]
        full_desc = f"{desc} {MARK} Stand: {datetime.now():%d.%m.%Y}."
        row = self.h.query("SELECT playlist_id FROM auto_playlists WHERE key=?", (key,))
        pid = row[0]["playlist_id"] if row else None
        if pid:
            try:
                self.sp.replace_playlist_items(pid, uris)
                self.sp.update_playlist(pid, name=name, description=full_desc)
            except Exception as e:
                if getattr(e, "http_status", None) in (403, 404):   # in Spotify gelöscht -> neu anlegen
                    log.info("Playlist %s nicht mehr da, lege neu an", name)
                    pid = None
                else:
                    raise
        if not pid:
            pid = self.sp.create_playlist(name, full_desc)
            self.sp.replace_playlist_items(pid, uris)
        self._save(key, pid, name, len(uris))
        log.info("Playlist '%s' aktualisiert (%d Songs)", name, len(uris))
        return dict(key=key, ok=True, playlist_id=pid, count=len(uris), name=name)

    def save_period(self, rng: str, offset: int, n: int = 50) -> dict:
        """Rückblick als neue Playlist speichern (einmalig, wird nicht automatisch gepflegt)."""
        from stats import period
        P = period(rng, offset, self.stats.first_ts())
        tracks = self._top("AND started_at >= ? AND started_at < ?", (P["start"], P["end"]), n)
        if not tracks:
            raise ValueError("In diesem Zeitraum gibt es keine Songs mit Spotify-Adresse.")
        name = f"Rückblick {P['label']}"
        pid = self.sp.create_playlist(name, f"Deine Top {len(tracks)} aus {P['label']}. Erstellt von deinem Spotify-Display.")
        self.sp.replace_playlist_items(pid, [t["uri"] for t in tracks])
        return dict(playlist_id=pid, name=name, count=len(tracks))
