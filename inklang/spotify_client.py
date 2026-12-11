"""Spotify Web API: Wiedergabestatus, Warteschlange, Steuerung und Spotify-Connect-Geräte."""
from __future__ import annotations

import logging
import re
import threading
import time

import requests
import spotipy
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyOAuth
from urllib3.util.retry import Retry

from .model import Device, NowPlaying, QueueItem

log = logging.getLogger(__name__)

# Nach einer Änderung der Scopes muss auth.py einmal neu ausgeführt werden.
SCOPES = ("user-read-currently-playing user-read-playback-state user-modify-playback-state "
          "user-read-recently-played playlist-read-private playlist-modify-private playlist-modify-public "
          "user-library-read user-library-modify user-follow-read user-read-playback-position")


def make_auth(cfg: dict) -> SpotifyOAuth:
    s = cfg["spotify"]
    return SpotifyOAuth(
        client_id=s["client_id"],
        client_secret=s["client_secret"],
        redirect_uri=s["redirect_uri"],
        scope=SCOPES,
        cache_handler=CacheFileHandler(cache_path=s["cache_path"]),
        open_browser=False,
    )


def _pick_image(images: list[dict] | None) -> str | None:
    """Kleinstes Bild, das noch >= 110 px ist (spart Download auf dem Pi Zero)."""
    if not images:
        return None
    ok = [i for i in images if (i.get("width") or 0) >= 110]
    best = min(ok, key=lambda i: i["width"]) if ok else images[0]
    return best.get("url")


def _artists(item: dict) -> str:
    return ", ".join(a.get("name", "") for a in item.get("artists") or [])


def _image(images: list[dict] | None, want: int = 64) -> str | None:
    images = [i for i in images or [] if i and i.get("url")]
    if not images:
        return None
    ok = [i for i in images if (i.get("width") or want) >= want]
    return (min(ok, key=lambda i: i.get("width") or 0) if ok else images[0])["url"]


def _search_item(kind: str, it: dict) -> dict | None:
    """Einheitliches Format für Suchergebnisse."""
    if not it or not it.get("uri"):
        return None
    if kind == "track":
        alb = it.get("album") or {}
        return dict(type="track", uri=it["uri"], name=it.get("name", ""), sub=_artists(it),
                    detail=alb.get("name", ""), image=_image(alb.get("images")), duration_ms=it.get("duration_ms"))
    if kind == "artist":
        return dict(type="artist", uri=it["uri"], name=it.get("name", ""), sub="Künstler", image=_image(it.get("images")))
    if kind == "album":
        year = (it.get("release_date") or "")[:4]
        return dict(type="album", uri=it["uri"], name=it.get("name", ""), sub=_artists(it),
                    detail=f"Album {year}".strip(), image=_image(it.get("images")))
    if kind == "playlist":
        owner = (it.get("owner") or {}).get("display_name") or ""
        return dict(type="playlist", uri=it["uri"], name=it.get("name", ""), sub=f"Playlist von {owner}" if owner else "Playlist",
                    image=_image(it.get("images")))
    if kind == "show":
        return dict(type="show", uri=it["uri"], name=it.get("name", ""), sub="Podcast", image=_image(it.get("images")))
    if kind == "episode":
        return dict(type="episode", uri=it["uri"], name=it.get("name", ""), sub=(it.get("show") or {}).get("name") or "Folge",
                    detail=(it.get("release_date") or ""), image=_image(it.get("images")), duration_ms=it.get("duration_ms"))
    return None


def _artist_list(item: dict) -> list[tuple[str, str]]:
    return [(a.get("id") or "", a.get("name", "")) for a in item.get("artists") or [] if a.get("name")]


def _queue_item(item: dict) -> QueueItem:
    if item.get("type") == "episode":
        return QueueItem(item.get("name", ""), (item.get("show") or {}).get("name", ""), "episode")
    return QueueItem(item.get("name", ""), _artists(item), "track")


# Threads, deren Spotify-Aufrufe gedrosselt werden (Namen siehe threading.Thread(name=...))
BACKGROUND_THREADS = {"releases", "genres", "scheduler"}
BG_PER_HOUR = 20     # Standard; einstellbar unter [spotify] background_per_hour
PROBE_EVERY = 600    # während einer Sperre alle 10 Minuten eine Probe-Anfrage (je Aufrufart)
BG_BURST = 8         # so viele dürfen am Stück kommen (z. B. Discover-Weekly-Abruf)


class RateLimited(Exception):
    """Spotify hat das Kontingent gesperrt (HTTP 429 mit langem Retry-After)."""

    http_status = 429

    def __init__(self, until: float, key: str = ""):
        self.until, self.key = until, key
        self.msg = ("Spotify-Limit erreicht – zu viele Anfragen. Spotify gibt die Verbindung um "
                    + time.strftime("%H:%M Uhr" + (" (morgen)" if time.localtime(until).tm_yday != time.localtime().tm_yday else ""),
                                    time.localtime(until)) + " wieder frei.")
        super().__init__(self.msg)


_ID = re.compile(r"(?<=/)[0-9A-Za-z]{22}(?=/|$)")


def _call_key(fn, args) -> str:
    """Name der Aufrufart, z. B. "current_playback" oder "GET artists/{id}/albums"."""
    name = getattr(fn, "__name__", str(fn))
    if name in ("_get", "_post", "_put", "_delete") and args:
        path = str(args[0]).split("?")[0].replace("https://api.spotify.com/v1/", "")
        return f"{name[1:].upper()} {_ID.sub('{id}', '/' + path).lstrip('/')}"
    return name


def _retry_after(e) -> int:
    try:
        return max(0, int(float((getattr(e, "headers", None) or {}).get("Retry-After", 60))))
    except (TypeError, ValueError):
        return 60


class Usage:
    """Zählt Spotify-Anfragen pro Tag (für die System-Seite)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.day = ""
        self.total = self.background = 0
        self.hours: list[int] = [0] * 24

    def count(self, background: bool) -> None:
        t = time.localtime()
        day = time.strftime("%Y-%m-%d", t)
        with self.lock:
            if day != self.day:
                self.day, self.total, self.background, self.hours = day, 0, 0, [0] * 24
            self.total += 1
            self.background += background
            self.hours[t.tm_hour] += 1

    def snapshot(self) -> dict:
        with self.lock:
            return dict(day=self.day, total=self.total, background=self.background, hours=list(self.hours))


class StallGuard:
    """Erkennt einen hängengebliebenen Wiedergabestatus.

    Die Spotify-App am PC meldet gelegentlich minutenlang "spielt", obwohl nichts läuft:
    gleicher Titel, Fortschritt bewegt sich nicht (oft genau am Songende). Dann gilt die
    Wiedergabe als pausiert – sonst bleiben Display und Webapp auf einem alten Stand stehen
    und der Sleep-Bildschirm kommt nie.
    """

    MIN_GAP = 4.0   # Sekunden zwischen zwei Abfragen, ab denen ein stehender Fortschritt auffällt

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.last: tuple[str, int, float] | None = None
        self.stalled = False

    def check(self, pb: NowPlaying | None) -> NowPlaying | None:
        now = self.clock()
        if pb is None or not pb.is_playing or pb.kind == "ad":
            self.last, self.stalled = None, False
            return pb
        prev = self.last
        if prev and prev[0] == pb.item_id and prev[1] == pb.progress_ms and now - prev[2] >= self.MIN_GAP:
            if not self.stalled:
                log.warning("Spotify meldet „spielt“, aber der Fortschritt steht (%s, %s ms) – werte als pausiert",
                            pb.title, pb.progress_ms)
            self.stalled = True
            pb.is_playing = False
            return pb               # Zeitpunkt der ersten Beobachtung behalten
        if prev is None or prev[0] != pb.item_id or prev[1] != pb.progress_ms:
            if self.stalled:
                log.info("Wiedergabe läuft wieder")
            self.stalled = False
            self.last = (pb.item_id, pb.progress_ms, now)
        return pb


def parse_playback(data: dict | None) -> NowPlaying | None:
    """None = gar nichts aktiv (kein Gerät / nichts geladen)."""
    if not data:
        return None
    dev = data.get("device") or {}
    common = dict(
        progress_ms=data.get("progress_ms") or 0,
        is_playing=bool(data.get("is_playing")),
        device=dev.get("name", ""),
        device_id=dev.get("id") or "",
        volume=dev.get("volume_percent"),
        shuffle=bool(data.get("shuffle_state")),
        repeat=data.get("repeat_state") if data.get("repeat_state") in ("off", "context", "track") else "off",
        context_uri=(data.get("context") or {}).get("uri") or "",
    )
    item = data.get("item")
    if data.get("currently_playing_type") == "ad" or (item is None and data.get("is_playing")):
        return NowPlaying("ad", "ad", "Werbung", "Gleich geht's weiter", "", duration_ms=0, **common)
    if not item:
        return None

    if item.get("type") == "episode":
        show = item.get("show") or {}
        return NowPlaying(
            kind="episode",
            item_id=item.get("id") or item.get("uri", ""),
            title=item.get("name", ""),
            subtitle=show.get("name", ""),
            album="",
            duration_ms=item.get("duration_ms") or 0,
            cover_url=_pick_image(item.get("images") or show.get("images")),
            uri=item.get("uri", ""),
            **common,
        )
    album = item.get("album") or {}
    return NowPlaying(
        kind="track",
        item_id=item.get("id") or item.get("uri", ""),
        title=item.get("name", ""),
        subtitle=_artists(item),
        album=album.get("name", ""),
        duration_ms=item.get("duration_ms") or 0,
        cover_url=_pick_image(album.get("images")),
        uri=item.get("uri", ""),
        artists=_artist_list(item),
        year=(album.get("release_date") or "")[:4],
        **common,
    )


class SpotifyClient:
    """Wird von Display-Schleife und Webapp gleichzeitig benutzt -> alle Aufrufe hinter einem Lock."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.sp = spotipy.Spotify(auth_manager=make_auth(cfg), requests_timeout=10, retries=2)
        # Wichtig: spotipy/urllib3 würden bei 429 brav "Retry-After" abwarten – bei aufgebrauchtem
        # Tageskontingent sind das ~24 Stunden, in denen der Aufruf (samt Lock) einfach hängt.
        # Darum 429 nie automatisch wiederholen, sondern selbst behandeln (siehe _call).
        retry = Retry(total=2, connect=None, read=False, status=2, backoff_factor=0.5,
                      allowed_methods=frozenset(["GET", "POST", "PUT", "DELETE"]),
                      status_forcelist=(500, 502, 503, 504), respect_retry_after_header=False)
        adapter = requests.adapters.HTTPAdapter(max_retries=retry)
        self.sp._session.mount("https://", adapter)
        self.sp._session.mount("http://", adapter)
        self.lock = threading.Lock()
        self.stall = StallGuard()
        self.usage = Usage()
        # Sperren gelten bei Spotify pro Endpunkt-Gruppe: "was läuft" kann gehen, während
        # z. B. Pause oder Künstler-Alben gesperrt sind. Darum je Aufrufart merken.
        self.cooldowns: dict[str, float] = {}
        self._probes: dict[str, float] = {}   # während einer Sperre: wann vorsichtig nachgefragt wird
        self._bucket = (BG_BURST, time.monotonic())   # (Guthaben, Zeitpunkt) für Hintergrund-Aufrufe

    # ---- Kontingent
    def limited_until(self, key: str | None = None) -> float:
        """Bis wann (Unix-Zeit) Spotify diese Aufrufart sperrt – 0, wenn frei. Ohne key: späteste Sperre."""
        now = time.time()
        if key is not None:
            v = self.cooldowns.get(key, 0.0)
            return v if v > now else 0.0
        return max((v for v in self.cooldowns.values() if v > now), default=0.0)

    def blocked(self) -> dict[str, float]:
        now = time.time()
        return {k: v for k, v in self.cooldowns.items() if v > now}

    def _wait_background_budget(self) -> None:
        """Hintergrund-Threads (Neuheiten, Genres, Zeitplaner) teilen sich ein festes Stundenbudget.

        Display und Webapp sind nie gedrosselt – sie sollen sofort reagieren.
        """
        per_hour = max(1, int(self.cfg["spotify"].get("background_per_hour", BG_PER_HOUR)))
        rate = per_hour / 3600
        while True:
            with self.lock:
                tokens, at = self._bucket
                now = time.monotonic()
                tokens = min(BG_BURST, tokens + (now - at) * rate)
                if tokens >= 1:
                    self._bucket = (tokens - 1, now)
                    return
                self._bucket = (tokens, now)
                wait = (1 - tokens) / rate
            time.sleep(min(wait, 60))

    def _call(self, fn, *args, **kwargs):
        key = _call_key(fn, args)
        background = threading.current_thread().name in BACKGROUND_THREADS
        until = self.limited_until(key)
        if until:
            # Spotify hebt Sperren oft früher auf als angekündigt: einmal pro Stunde
            # mit einer einzigen Anfrage nachsehen, sonst ohne Netz ablehnen.
            if background or time.time() < self._probes.get(key, 0.0):
                raise RateLimited(until, key)
            self._probes[key] = time.time() + PROBE_EVERY
        if background:
            self._wait_background_budget()
        with self.lock:
            for attempt in range(2):
                self.usage.count(background)
                try:
                    result = fn(*args, **kwargs)
                    if self.cooldowns.pop(key, None):
                        log.info("Spotify antwortet wieder (%s) – Sperre früher vorbei als angekündigt", key)
                    return result
                except spotipy.SpotifyException as e:
                    if e.http_status == 429:
                        wait = _retry_after(e)
                        if wait <= 10 and attempt == 0:      # kurzer Stau: einmal kurz warten
                            time.sleep(wait or 1)
                            continue
                        until = self.cooldowns[key] = time.time() + wait
                        self._probes[key] = time.time() + PROBE_EVERY
                        log.error("Spotify sperrt %s bis %s (%d Min, Kontingent aufgebraucht)", key,
                                  time.strftime("%d.%m. %H:%M", time.localtime(until)), wait // 60)
                        raise RateLimited(until, key) from None
                    # Spotify senkt Höchstwerte für "limit" teils ohne Ankündigung (z. B. Künstler-Alben).
                    # Dann einmal mit 10 wiederholen – alle Aufrufer blättern über len(items).
                    if e.http_status == 400 and "Invalid limit" in str(e) and (kwargs.get("limit") or 0) > 10 and attempt == 0:
                        log.info("Spotify akzeptiert limit=%s nicht mehr, nehme 10", kwargs["limit"])
                        kwargs = {**kwargs, "limit": 10}
                        continue
                    raise

    # ---- lesen
    def playback(self) -> NowPlaying | None:
        return self.stall.check(parse_playback(self._call(self.sp.current_playback, additional_types="episode")))

    def queue(self, n: int = 3) -> list[QueueItem]:
        try:
            data = self._call(self.sp.queue) or {}
        except Exception as e:  # Warteschlange ist "nice to have"
            log.warning("Warteschlange nicht abrufbar: %s", e)
            return []
        return [_queue_item(i) for i in (data.get("queue") or [])[:n] if i]

    def devices(self) -> list[Device]:
        data = self._call(self.sp.devices) or {}
        return [Device(d.get("id") or "", d.get("name", "?"), d.get("type", ""),
                       bool(d.get("is_active")), d.get("volume_percent"))
                for d in data.get("devices") or [] if d.get("id")]

    def recently_played(self, limit: int = 50) -> list[dict]:
        """Zuletzt gespielte Songs (nur Songs, max. 50) – füllt Lücken, wenn der Pi aus war."""
        data = self._call(self.sp.current_user_recently_played, limit=limit) or {}
        out = []
        for it in data.get("items") or []:
            tr = it.get("track") or {}
            if not tr.get("name"):
                continue
            out.append(dict(played_at=it.get("played_at"), item_id=tr.get("id") or tr.get("uri"),
                            uri=tr.get("uri", ""), title=tr["name"], artists=_artist_list(tr),
                            album=(tr.get("album") or {}).get("name", ""),
                            duration_ms=tr.get("duration_ms") or 0))
        return out

    def artist_genres(self, artist_id: str) -> list[str]:
        return list((self._call(self.sp.artist, artist_id) or {}).get("genres") or [])

    def track_artists(self, track_id: str) -> list[tuple[str, str]]:
        return _artist_list(self._call(self.sp.track, track_id) or {})

    def track_year(self, track_id: str) -> str:
        """Erscheinungsjahr des Albums (für Songs über den Pi-Lautsprecher, dort fehlt es)."""
        return ((self._call(self.sp.track, track_id) or {}).get("album") or {}).get("release_date", "")[:4]

    # ---- steuern (Spotify Premium nötig)
    def start(self, uri: str, position_ms: int = 0, device_id: str | None = None):
        """Bestimmten Song/Folge ab Position starten (z. B. Podcast weiterhören)."""
        self._call(self.sp.start_playback, device_id=device_id, uris=[uri], position_ms=max(0, int(position_ms)))

    def add_to_queue(self, uri: str):
        self._call(self.sp.add_to_queue, uri)

    def start_context(self, context_uri: str, device_id: str | None = None, offset: int | str | None = None,
                      position_ms: int | None = None):
        """Album, Playlist, Künstler oder Podcast abspielen (optional ab Position oder Song-URI)."""
        off = None if offset is None else ({"uri": offset} if isinstance(offset, str) else {"position": int(offset)})
        self._call(self.sp.start_playback, device_id=device_id, context_uri=context_uri, offset=off,
                   position_ms=position_ms)

    def start_uris(self, uris: list[str], device_id: str | None = None):
        """Eine Liste von Songs abspielen (z. B. ein gespeicherter Wochen-Schnappschuss)."""
        self._call(self.sp.start_playback, device_id=device_id, uris=uris[:100])

    def play_liked(self, device_id: str | None = None):
        """Lieblingssongs abspielen – als Kontext wie in der App, sonst die neuesten 50 als Liste."""
        try:
            if not getattr(self, "_me_id", None):
                self._me_id = (self._call(self.sp.me) or {}).get("id")
            if self._me_id:
                self.start_context(f"spotify:user:{self._me_id}:collection", device_id)
                return
        except RateLimited:
            raise
        except spotipy.SpotifyException as e:
            if e.http_status in (401, 403, 404):          # kein Gerät / keine Berechtigung: Liste hilft nicht
                raise
            log.info("Lieblingssongs als Kontext abgelehnt (%s), spiele sie als Liste", e.http_status)
        data = self._call(self.sp.current_user_saved_tracks, limit=50) or {}
        uris = [(it.get("track") or {}).get("uri") for it in data.get("items") or [] if it]
        uris = [u for u in uris if u]
        if not uris:
            raise ValueError("Du hast noch keine Lieblingssongs.")
        self.start_uris(uris, device_id)

    def queue_tracks(self) -> list[dict]:
        """Aktueller Song + Warteschlange als Liste (für den Discover-Weekly-Schnappschuss)."""
        data = self._call(self.sp.queue) or {}
        items = [data.get("currently_playing")] + list(data.get("queue") or [])
        out = []
        for t in items:
            if not t or t.get("type") != "track" or not t.get("uri"):
                continue
            alb = t.get("album") or {}
            out.append(dict(uri=t["uri"], id=t.get("id") or "", title=t.get("name", ""), artist=_artists(t),
                            album=alb.get("name", ""), image=_image(alb.get("images"), 64),
                            duration_ms=t.get("duration_ms") or 0))
        return out

    # ---- Suche & Playlists
    SEARCH_TYPES = ("track", "artist", "album", "playlist", "show", "episode")

    def search(self, q: str, types: tuple[str, ...] = SEARCH_TYPES, limit: int = 10) -> dict:
        # Im Development Mode liefert Spotify höchstens 10 Treffer pro Typ.
        # Kein market="from_token": das scheitert ohne den Scope user-read-private und
        # ist unnötig, weil Spotify bei Nutzer-Tokens ohnehin das Land des Kontos nimmt.
        data = self._call(self.sp.search, q=q, limit=min(10, limit), type=",".join(types)) or {}
        out = {}
        for t in types:
            items = (data.get(t + "s") or {}).get("items") or []
            out[t] = [x for x in (_search_item(t, it) for it in items) if x]
        return out

    def my_playlists(self, limit: int = 50) -> list[dict]:
        data = self._call(self.sp.current_user_playlists, limit=limit) or {}
        out = []
        for p in data.get("items") or []:
            if not p:
                continue
            total = ((p.get("items") or p.get("tracks") or {}) or {}).get("total")
            out.append(dict(id=p.get("id"), uri=p.get("uri"), name=p.get("name", ""), total=total,
                            owner=(p.get("owner") or {}).get("display_name") or "", image=_image(p.get("images"))))
        return out

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> str:
        """Neue Playlist im eigenen Konto (POST /me/playlists – der neue Pfad für Development-Mode-Apps)."""
        data = self._call(self.sp._post, "me/playlists",
                          payload={"name": name[:100], "description": description[:300], "public": public})
        return data["id"]

    def update_playlist(self, playlist_id: str, name: str | None = None, description: str | None = None):
        payload = {k: v for k, v in (("name", name), ("description", description)) if v is not None}
        if payload:
            self._call(self.sp._put, f"playlists/{playlist_id}", payload=payload)

    # ---- Bibliothek & Neuheiten (normalisierte Rückgaben, damit die Simulation dasselbe liefern kann)
    def saved_tracks_page(self, offset: int = 0, limit: int = 50) -> tuple[list[dict], int]:
        data = self._call(self.sp.current_user_saved_tracks, limit=limit, offset=offset) or {}
        items = [dict(added_at=it.get("added_at"), artists=_artist_list(it.get("track") or {}))
                 for it in data.get("items") or [] if it and it.get("track")]
        return items, int(data.get("total") or 0)

    def followed_artists(self) -> list[tuple[str, str]]:
        out, after = [], None
        while True:
            data = (self._call(self.sp.current_user_followed_artists, limit=50, after=after) or {}).get("artists") or {}
            out += [(a["id"], a.get("name", "")) for a in data.get("items") or [] if a and a.get("id")]
            after = (data.get("cursors") or {}).get("after")
            if not after or not data.get("next"):
                return out

    def artist_releases(self, artist_id: str) -> list[dict]:
        data = self._call(self.sp._get, f"artists/{artist_id}/albums", include_groups="album,single",
                          limit=10) or {}
        out = []
        for a in data.get("items") or []:
            if not a or not a.get("id"):
                continue
            out.append(dict(id=a["id"], uri=a.get("uri"), name=a.get("name", ""), album_type=a.get("album_type", "album"),
                            release_date=a.get("release_date") or "", precision=a.get("release_date_precision") or "day",
                            total_tracks=a.get("total_tracks") or 0, image=_image(a.get("images"), 300),
                            artists=[x.get("name", "") for x in a.get("artists") or []]))
        return out

    def album_tracks(self, album_id: str, limit: int = 10) -> list[dict]:
        data = self._call(self.sp.album_tracks, album_id, limit=limit) or {}
        return [dict(uri=t.get("uri"), name=t.get("name", "")) for t in data.get("items") or [] if t and t.get("uri")]

    def saved_shows(self) -> list[dict]:
        out, offset = [], 0
        while True:
            data = self._call(self.sp.current_user_saved_shows, limit=50, offset=offset) or {}
            items = data.get("items") or []
            for it in items:
                sh = (it or {}).get("show") or {}
                if sh.get("id"):
                    out.append(dict(id=sh["id"], uri=sh.get("uri"), name=sh.get("name", ""), image=_image(sh.get("images"), 300)))
            offset += len(items)
            if not items or not data.get("next"):
                return out

    def episode_resume(self, episode_id: str) -> tuple[bool, int] | None:
        """Spotifys eigener Stand einer Folge: (fertig gehört, Position in ms)."""
        rp = (self._call(self.sp.episode, episode_id) or {}).get("resume_point")
        if not rp:
            return None
        return bool(rp.get("fully_played")), int(rp.get("resume_position_ms") or 0)

    def show_episodes(self, show_id: str, limit: int = 10) -> list[dict]:
        data = self._call(self.sp.show_episodes, show_id, limit=limit) or {}
        out = []
        for e in data.get("items") or []:
            if not e or not e.get("id"):
                continue
            rp = e.get("resume_point") or {}
            out.append(dict(id=e["id"], uri=e.get("uri"), name=e.get("name", ""), release_date=e.get("release_date") or "",
                            duration_ms=e.get("duration_ms") or 0, image=_image(e.get("images"), 300),
                            resume_ms=rp.get("resume_position_ms"), fully_played=bool(rp.get("fully_played")),
                            description=(e.get("description") or "")[:400]))
        return out

    def save_to_library(self, uris: list[str]):
        """PUT /me/library – der neue, einheitliche Speicher-Endpunkt (URIs als Query-Parameter, max. 40)."""
        self._call(self.sp._put, "me/library", uris=",".join(uris[:40]))

    def replace_playlist_items(self, playlist_id: str, uris: list[str]):
        """Inhalt ersetzen (PUT/POST /playlists/{id}/items, höchstens 100 pro Aufruf)."""
        self._call(self.sp._put, f"playlists/{playlist_id}/items", payload={"uris": uris[:100]})
        for i in range(100, len(uris), 100):
            self._call(self.sp._post, f"playlists/{playlist_id}/items", payload={"uris": uris[i:i + 100]})

    def play(self):
        self._call(self.sp.start_playback)

    def pause(self, device_id: str | None = None):
        self._call(self.sp.pause_playback, device_id=device_id)

    def next(self):
        self._call(self.sp.next_track)

    def seek(self, position_ms: int = 0):
        self._call(self.sp.seek_track, max(0, int(position_ms)))

    def previous(self):
        """Zurück. Beim ersten Song einer Playlist/eines Albums lehnt Spotify das ab
        („Restriction violated“) – dann wie in der App den Song von vorn beginnen."""
        try:
            self._call(self.sp.previous_track)
        except spotipy.SpotifyException as e:
            if e.http_status == 403 and "Restriction violated" in str(e):
                log.info("Kein vorheriger Titel – Song beginnt von vorn")
                self._call(self.sp.seek_track, 0)
                return
            raise

    def volume(self, percent: int, device_id: str | None = None):
        self._call(self.sp.volume, max(0, min(100, int(percent))), device_id=device_id)

    def shuffle(self, state: bool):
        self._call(self.sp.shuffle, bool(state))

    def repeat(self, state: str):
        """Wiederholen: "off", "context" (Playlist/Album) oder "track" (Song)."""
        self._call(self.sp.repeat, state if state in ("off", "context", "track") else "off")

    def transfer(self, device_id: str, play: bool = True):
        """Spotify Connect: Wiedergabe auf ein anderes Gerät verschieben."""
        self._call(self.sp.transfer_playback, device_id, force_play=play)
