"""Simuliertes Spotify für --fake: Webapp, Display und Statistik ausprobieren ohne Konto.

Alle Künstler, Songs und Podcasts sind erfunden.
"""
from __future__ import annotations

import colorsys
import hashlib
import random
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .model import Device, NowPlaying, QueueItem

# (Künstler, Spotify-artige Genres, Beliebtheit)
ARTISTS = [
    ("Nordlicht Kollektiv", ["german indie", "indie rock"], 10),
    ("Die Stromer", ["german hip hop", "deutschrap"], 9),
    ("Lina Morgen", ["german pop", "dance pop"], 8),
    ("Blaue Stunde", ["dream pop", "shoegaze"], 7),
    ("MC Kiezkind", ["deutschrap", "trap"], 7),
    ("Velvet Static", ["synthwave", "electronic"], 6),
    ("Hafenklang", ["tech house", "minimal techno"], 6),
    ("Eisblume & Söhne", ["indie folk", "singer-songwriter"], 5),
    ("The Paper Moons", ["modern rock", "alternative rock"], 5),
    ("Juno Vale", ["r&b", "neo soul"], 5),
    ("Kaskade 7", ["melodic techno", "progressive house"], 4),
    ("Sora & Pike", ["k-pop", "pop"], 4),
    ("Grauzone Blech", ["punk rock", "deutschpunk"], 3),
    ("Eiche Rustikal", ["schlager", "partyschlager"], 3),
    ("Miles Quartett", ["jazz", "contemporary jazz"], 3),
    ("Orchester der Stille", ["classical", "modern classical"], 3),
    ("Iron Vesper", ["alternative metal", "metalcore"], 2),
    ("Selva Roja", ["reggaeton", "latin pop"], 2),
    ("Lofi Fuchs", ["lo-fi beats", "chillhop"], 4),
    ("Kassette 84", [], 2),               # ohne Genre (wie bei Spotify oft)
    ("Rosa Riviera", ["italo disco", "disco"], 2),
    ("Kling Glöckchen", ["christmas", "german pop"], 1),
]
EXTRA_ARTISTS = ["Polarlicht", "Mira Sand", "Kopfkino 3000", "Die Wellenbrecher", "Ella Funk"]
WORDS_A = ["Nacht", "Licht", "Regen", "Sommer", "Herz", "Stadt", "Welle", "Feuer", "Stern", "Wind", "Spiegel",
           "Neon", "Papier", "Echo", "Glas", "Sonne", "Nebel", "Funken"]
WORDS_B = ["über uns", "im Kopf", "ohne Ende", "aus Gold", "am Meer", "in Blau", "für immer", "bei dir",
           "um vier", "aus Glas", "im Herbst", "und Beton", "nach Hause", "auf Repeat"]
PODCASTS = [
    ("Technik für Feierabend", 52, 70),
    ("Zwei Tassen Geschichte", 40, 55),
    ("Der Laufpodcast", 25, 35),
    ("Kopf frei", 18, 25),
]
DEVICES_DEMO = ["Inklang", "iPhone", "Arbeitszimmer-PC", "Auto (CarPlay)"]


def _catalog(seed: int = 7):
    rnd = random.Random(seed)
    tracks = []
    for ai, (artist, _, pop) in enumerate(ARTISTS):
        albums = [f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)}".title() for _ in range(2)]
        for ti in range(4 + pop):
            title = f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)}"
            tid = f"t{ai:02d}{ti:02d}"
            tracks.append(dict(id=tid, uri=f"spotify:track:{tid}", title=title, artist=artist, artist_id=f"a{ai:02d}",
                               album=albums[ti % 2], duration=rnd.randint(150, 260) * 1000,
                               weight=pop * rnd.uniform(0.3, 1.6),
                               # ein Teil der Songs "erscheint" erst später -> Entdeckungen in der Statistik
                               release_back=999 if rnd.random() < 0.7 else rnd.randint(0, 380)))
    episodes = []
    for si, (show, n, mins) in enumerate(PODCASTS):
        for e in range(n):
            eid = f"e{si}{e:03d}"
            episodes.append(dict(id=eid, uri=f"spotify:episode:{eid}", title=f"Folge {e + 1}: {random.Random(e).choice(WORDS_A)} {random.Random(e + si).choice(WORDS_B)}",
                                 show=show, number=e, duration=rnd.randint(mins - 8, mins + 12) * 60_000))
    return tracks, episodes


TRACKS, EPISODES = _catalog()

# ------------------------------------------------------------- Demo-Cover
DEMO_COVER_DIR = Path(__file__).resolve().parents[1] / "cache" / "demo-covers"


def demo_cover(name: str) -> Path:
    """Erzeugt ein buntes Fantasie-Cover (nur für den Demo-Modus)."""
    DEMO_COVER_DIR.mkdir(parents=True, exist_ok=True)
    f = DEMO_COVER_DIR / (hashlib.sha1(name.encode()).hexdigest()[:12] + ".png")
    if f.exists():
        return f
    from PIL import Image, ImageDraw, ImageFont
    rnd = random.Random(name)
    hue = rnd.random()
    col = lambda h, l, s=0.65: tuple(int(c * 255) for c in colorsys.hls_to_rgb(h % 1, l, s))  # noqa: E731
    img = Image.new("RGB", (300, 300), col(hue, 0.25))
    d = ImageDraw.Draw(img)
    for y in range(300):                    # Verlauf
        d.line((0, y, 300, y), fill=col(hue + y / 1200, 0.18 + 0.5 * y / 300))
    style = rnd.randint(0, 3)
    for _ in range(rnd.randint(3, 7)):
        c = col(hue + rnd.uniform(0.2, 0.8), rnd.uniform(0.35, 0.85))
        x, y, r = rnd.randint(0, 300), rnd.randint(0, 300), rnd.randint(25, 120)
        if style == 0:
            d.ellipse((x - r, y - r, x + r, y + r), fill=c)
        elif style == 1:
            d.rectangle((x - r, y - r // 3, x + r, y + r // 3), fill=c)
        elif style == 2:
            d.polygon([(x, y - r), (x + r, y + r), (x - r, y + r)], fill=c)
        else:
            d.ellipse((x - r, y - r, x + r, y + r), outline=c, width=rnd.randint(6, 18))
    try:
        fnt = ImageFont.truetype("DejaVuSans-Bold.ttf", 30)
    except OSError:
        fnt = ImageFont.load_default()
    d.text((20, 250), name[:18].upper(), font=fnt, fill=(255, 255, 255))
    img.save(f)
    return f


def cover_url(name: str) -> str:
    return demo_cover(name).as_uri()          # file://… – lädt render.load_cover direkt


def cover_web(name: str) -> str:
    return "/demo-cover/" + demo_cover(name).name
ARTIST_GENRES = {f"a{i:02d}": g for i, (_, g, _) in enumerate(ARTISTS)}


def _np_track(t: dict, pos: int, playing: bool, dev: Device) -> NowPlaying:
    return NowPlaying("track", t["id"], t["title"], t["artist"], t["album"], pos, t["duration"], playing,
                      dev.name, cover_url(f"{t['artist']}|{t['album']}"), volume=dev.volume, device_id=dev.id, uri=t["uri"],
                      artists=[(t["artist_id"], t["artist"])], year=str(1970 + sum(map(ord, t["id"])) % 55))


def _np_episode(e: dict, pos: int, playing: bool, dev: Device) -> NowPlaying:
    return NowPlaying("episode", e["id"], e["title"], e["show"], "", pos, e["duration"], playing,
                      dev.name, cover_url(e["show"]), volume=dev.volume, device_id=dev.id, uri=e["uri"])


class FakeSpotify:
    def __init__(self):
        self.lock = threading.Lock()
        rnd = random.Random()
        self.playlist = rnd.sample(TRACKS, 12)
        self.playlist.insert(2, EPISODES[-3])
        self.items = list(self.playlist)
        self.idx, self.pos, self.playing, self.t = 0, 83_000, True, time.time()
        self.shuffle_on = False
        self.playlists: dict[str, dict] = {}
        self.devices_ = [Device("pi", "Inklang", "Speaker", True, 62),
                         Device("phone", "iPhone", "Smartphone", False, 80),
                         Device("pc", "Arbeitszimmer-PC", "Computer", False, 40)]

    def _dur(self, i):
        return self.items[i % len(self.items)].get("duration")

    def _tick(self):
        now = time.time()
        if self.playing:
            self.pos += int((now - self.t) * 1000)
            while self.pos >= self._dur(self.idx):
                self.pos -= self._dur(self.idx)
                self.idx = (self.idx + 1) % len(self.items)
        self.t = now

    def _np(self, it, pos, dev):
        return (_np_episode if "show" in it else _np_track)(it, pos, self.playing, dev)

    def playback(self) -> NowPlaying | None:
        with self.lock:
            self._tick()
            dev = next(d for d in self.devices_ if d.is_active)
            np = self._np(self.items[self.idx], self.pos, dev)
            np.shuffle = self.shuffle_on
            np.repeat = getattr(self, "repeat_state", "off")
            np.context_uri = getattr(self, "context", "")
            return np

    def queue(self, n: int = 3) -> list[QueueItem]:
        out = []
        for i in range(1, n + 1):
            it = self.items[(self.idx + i) % len(self.items)]
            out.append(QueueItem(it["title"], it.get("show") or it["artist"], "episode" if "show" in it else "track"))
        return out

    def devices(self):
        return list(self.devices_)

    def recently_played(self, limit: int = 50):
        return []

    def artist_genres(self, artist_id: str) -> list[str]:
        return list(ARTIST_GENRES.get(artist_id, []))

    def track_year(self, track_id: str) -> str:
        return str(1970 + sum(map(ord, track_id)) % 55)

    def track_artists(self, track_id: str):
        t = next((t for t in TRACKS if t["id"] == track_id), None)
        return [(t["artist_id"], t["artist"])] if t else []

    def play(self):
        with self.lock:
            self._tick(); self.playing = True

    def pause(self, device_id: str | None = None):
        with self.lock:
            self._tick(); self.playing = False

    def next(self):
        with self.lock:
            self.idx, self.pos = (self.idx + 1) % len(self.items), 0

    def seek(self, position_ms: int = 0):
        with self.lock:
            self._tick()
            self.pos, self.t = int(position_ms), time.time()

    def previous(self):
        with self.lock:
            self.idx, self.pos = (self.idx - 1) % len(self.items), 0

    def volume(self, percent: int, device_id: str | None = None):
        for d in self.devices_:
            if (d.id == device_id) if device_id else d.is_active:
                d.volume = percent

    def repeat(self, state: str):
        self.repeat_state = state

    def shuffle(self, state: bool):
        self.shuffle_on = bool(state)

    def transfer(self, device_id: str, play: bool = True):
        for d in self.devices_:
            d.is_active = d.id == device_id
        if play:
            self.play()

    def _activate(self, device_id):
        if device_id:
            for d in self.devices_:
                d.is_active = d.id == device_id

    def start(self, uri: str, position_ms: int = 0, device_id: str | None = None):
        it = next((x for x in TRACKS + EPISODES + list(self._mix_items.values()) if x["uri"] == uri), None)
        if not it:
            raise ValueError("Unbekannte URI")
        self._activate(device_id)
        self.context = ""
        with self.lock:
            self.items.insert(self.idx + 1, it)
            self.idx, self.pos, self.playing, self.t = self.idx + 1, int(position_ms), True, time.time()

    def add_to_queue(self, uri: str):
        it = next((x for x in TRACKS + EPISODES if x["uri"] == uri), None)
        if not it:
            raise ValueError("Unbekannte URI")
        with self.lock:
            self.items.insert(self.idx + 1, it)

    # ---- Discover Weekly / Release Radar (simuliert: 30 Songs, jede Woche andere)
    @property
    def _mix_items(self) -> dict:
        if not hasattr(self, "_mixcache"):
            self._mixcache = {}
        return self._mixcache

    def _mix(self, key: str) -> list[dict]:
        from .mixes import week_key
        kind = "dw" if "discover" in key else "rr"
        rnd = random.Random(key + week_key(kind))
        out = []
        for i in range(30):
            a = rnd.choice(ARTISTS + [(n, [], 1) for n in EXTRA_ARTISTS])[0]
            title = f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)}"
            tid = f"m{kind}{week_key(kind).replace('-', '')}{i:02d}"
            t = dict(id=tid, uri=f"spotify:track:{tid}", title=title, artist=a, artist_id="", album=f"{title.title()}",
                     duration=rnd.randint(150, 250) * 1000)
            self._mix_items[t["uri"]] = t
            out.append(t)
        return out

    def queue_tracks(self) -> list[dict]:
        with self.lock:
            items = self.items[self.idx:self.idx + 21]
        return [dict(uri=t["uri"], id=t["id"], title=t["title"], artist=t.get("artist", ""), album=t.get("album", ""),
                     image=cover_web(f"{t.get('artist')}|{t.get('album')}"), duration_ms=t["duration"])
                for t in items if "show" not in t]

    def start_uris(self, uris: list[str], device_id: str | None = None):
        pool = [x for u in uris for x in [next((t for t in TRACKS + list(self._mix_items.values()) if t["uri"] == u), None)] if x]
        if not pool:
            raise ValueError("Unbekannte URIs")
        self._activate(device_id)
        self.context = ""
        with self.lock:
            self.items = pool
            self.idx, self.pos, self.playing, self.t = 0, 0, True, time.time()

    def episode_resume(self, episode_id: str):
        # Demo: jede dritte Folge wurde „woanders“ zu Ende gehört
        return (True, 0) if sum(map(ord, episode_id)) % 3 == 0 else None

    def play_liked(self, device_id: str | None = None):
        self.start_uris([t["uri"] for t in random.Random(7).sample(TRACKS, 15)], device_id)

    # ---- Suche & Playlists (simuliert)
    SEARCH_TYPES = ("track", "artist", "album", "playlist", "show", "episode")

    def start_context(self, context_uri: str, device_id: str | None = None, offset=None, position_ms=None):
        parts = context_uri.split(":")
        kind, key = parts[1], (parts[2] if len(parts) > 2 else "")
        self._activate(device_id)
        self.context = context_uri
        if kind == "playlist" and key.startswith("37i9dQZEVX"):      # Discover Weekly / Release Radar
            pool = self._mix(key)
            idx = 0
            if isinstance(offset, int):
                idx = min(offset, len(pool) - 1)
            elif isinstance(offset, str):
                idx = next((i for i, t in enumerate(pool) if t["uri"] == offset), 0)
            with self.lock:
                self.items = list(pool)
                self.idx, self.pos, self.playing, self.t = idx, int(position_ms or 0), True, time.time()
            return
        if kind == "artist":
            pool = [t for t in TRACKS if t["artist_id"] == key]
        elif kind == "show":
            pool = [e for e in EPISODES if f"s{e['id'][1]}" == key]
        elif kind == "playlist" and key in self.playlists:
            pool = [x for x in TRACKS if x["uri"] in self.playlists[key]["uris"]]
        else:
            pool = [t for t in TRACKS if t["album"].lower().replace(" ", "") == (key or "")]
        pool = pool or random.sample(TRACKS, 10)
        with self.lock:
            self.items = list(pool)
            self.idx, self.pos, self.playing, self.t = 0, 0, True, time.time()

    def search(self, q: str, types=SEARCH_TYPES, limit: int = 10) -> dict:
        ql = q.lower()
        out = {t: [] for t in types}
        if "track" in types:
            out["track"] = [dict(type="track", uri=t["uri"], name=t["title"], sub=t["artist"], detail=t["album"],
                                 image=cover_web(f"{t['artist']}|{t['album']}"), duration_ms=t["duration"])
                            for t in TRACKS if ql in t["title"].lower() or ql in t["artist"].lower()][:limit]
        if "artist" in types:
            out["artist"] = [dict(type="artist", uri=f"spotify:artist:a{i:02d}", name=a, sub="Künstler", image=None)
                             for i, (a, _, _) in enumerate(ARTISTS) if ql in a.lower()][:limit]
        if "album" in types:
            seen = {}
            for t in TRACKS:
                if ql in t["album"].lower() or ql in t["artist"].lower():
                    seen.setdefault(t["album"], t)
            out["album"] = [dict(type="album", uri="spotify:album:" + a.lower().replace(" ", ""), name=a, sub=t["artist"],
                                 detail="Album", image=cover_web(f"{t['artist']}|{a}")) for a, t in list(seen.items())[:limit]]
        if "show" in types:
            out["show"] = [dict(type="show", uri=f"spotify:show:s{i}", name=n, sub="Podcast", image=cover_web(n))
                           for i, (n, _, _) in enumerate(PODCASTS) if ql in n.lower()][:limit]
        if "episode" in types:
            out["episode"] = [dict(type="episode", uri=e["uri"], name=e["title"], sub=e["show"], detail="", image=None,
                                   duration_ms=e["duration"]) for e in EPISODES if ql in e["title"].lower()][:limit]
        if "playlist" in types:
            out["playlist"] = [dict(type="playlist", uri=f"spotify:playlist:{k}", name=p["name"], sub="Playlist von dir",
                                    image=None) for k, p in self.playlists.items() if ql in p["name"].lower()][:limit]
        return out

    def my_playlists(self, limit: int = 50):
        own = [dict(id=k, uri=f"spotify:playlist:{k}", name=p["name"], total=len(p["uris"]), owner="Du", image=None)
               for k, p in self.playlists.items()]
        return own + [dict(id="demo1", uri="spotify:playlist:demo1", name="Sommer 2025", total=42, owner="Du", image=None),
                      dict(id="demo2", uri="spotify:playlist:demo2", name="Kochen & Wein", total=31, owner="Du", image=None)]

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> str:
        self._pl_counter = getattr(self, "_pl_counter", 0) + 1
        pid = f"pl{self._pl_counter:03d}"
        self.playlists[pid] = dict(name=name, description=description, uris=[])
        return pid

    def update_playlist(self, playlist_id: str, name=None, description=None):
        p = self.playlists.get(playlist_id)
        if p is None:
            e = Exception("Not found"); e.http_status = 404; raise e
        if name:
            p["name"] = name
        if description:
            p["description"] = description

    # ---- Bibliothek & Neuheiten (simuliert, Datumsangaben relativ zu heute)
    def saved_tracks_page(self, offset: int = 0, limit: int = 50):
        rnd = random.Random(5)
        liked = [t for t in TRACKS if rnd.random() < 0.55]
        items = [dict(added_at="2026-01-01T00:00:00Z", artists=[(t["artist_id"], t["artist"])]) for t in liked]
        # ein paar Lieblingssongs von Künstlern, die im Verlauf nicht vorkommen
        items += [dict(added_at="2026-01-01T00:00:00Z", artists=[(f"x{i}", n)]) for i, n in enumerate(EXTRA_ARTISTS)]
        return items[offset:offset + limit], len(items)

    def followed_artists(self):
        return [(f"a{i:02d}", ARTISTS[i][0]) for i in (0, 2, 5, 14)]

    def artist_releases(self, artist_id: str) -> list[dict]:
        rnd = random.Random("rel" + artist_id)
        name = dict([(f"a{i:02d}", a[0]) for i, a in enumerate(ARTISTS)] + [(f"x{i}", n) for i, n in enumerate(EXTRA_ARTISTS)])[artist_id]
        out = []
        for k in range(rnd.choice([0, 1, 1, 2, 3])):
            single = rnd.random() < 0.6
            title = f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)}".title() if not single else f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)}"
            days = rnd.choice([1, 2, 4, 6, 9, 13, 18, 25, 33, 47, 70, 120, 200])
            rid = f"r{artist_id}{k}"
            out.append(dict(id=rid, uri=f"spotify:album:{rid}", name=title, album_type="single" if single else "album",
                            release_date=(date.today() - timedelta(days=days)).isoformat(), precision="day",
                            total_tracks=rnd.randint(1, 3) if single else rnd.randint(8, 14),
                            image=cover_web(f"{name}|{title}"), artists=[name]))
        return out

    def album_tracks(self, album_id: str, limit: int = 10):
        rnd = random.Random(album_id)
        return [dict(uri=f"spotify:track:{album_id}t{i}", name=f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)}")
                for i in range(rnd.randint(1, 4))]

    def saved_shows(self):
        return [dict(id=f"s{i}", uri=f"spotify:show:s{i}", name=n, image=cover_web(n)) for i, (n, _, _) in enumerate(PODCASTS)]

    def show_episodes(self, show_id: str, limit: int = 10):
        i = int(show_id[1:])
        eps = [e for e in EPISODES if e["show"] == PODCASTS[i][0]][-limit:][::-1]
        cadence = [7, 3, 14, 5][i]
        out = []
        for k, e in enumerate(eps):
            age = k * cadence + i
            state = random.Random(e["id"]).random()
            out.append(dict(id=e["id"], uri=e["uri"], name=e["title"], release_date=(date.today() - timedelta(days=age)).isoformat(),
                            duration_ms=e["duration"], image=cover_web(e["show"]),
                            resume_ms=int(e["duration"] * 0.4) if 0.5 < state < 0.7 else (e["duration"] if state > 0.7 else 0),
                            fully_played=state > 0.7 and k > 0, description=""))
        return out

    def save_to_library(self, uris):
        self.library = getattr(self, "library", set()) | set(uris)

    def replace_playlist_items(self, playlist_id: str, uris: list[str]):
        p = self.playlists.get(playlist_id)
        if p is None:
            e = Exception("Not found"); e.http_status = 404; raise e
        p["uris"] = list(uris)


# -------------------------------------------------------------- Demo-Verlauf
def seed_history(hist, days: int = 430, seed: int = 42) -> None:
    """Füllt eine leere Demo-Datenbank mit gut einem Jahr erfundenem Hörverlauf."""
    if hist.query("SELECT COUNT(*) AS n FROM plays")[0]["n"]:
        return
    rnd = random.Random(seed)
    rows = []
    today = date.today()
    show_progress = {s: 0 for s, _, _ in PODCASTS}
    by_show = {s: [e for e in EPISODES if e["show"] == s] for s, _, _ in PODCASTS}

    def add(kind, it, start, listened, device, position=None):
        rows.append(dict(started_at=start, ended_at=start + listened / 1000, kind=kind, item_key=it["id"],
                         uri=it["uri"], title=it["title"], artist=it.get("show") or it["artist"],
                         artists=it.get("show") or it["artist"], album=it.get("album", ""),
                         duration_ms=it["duration"], listened_ms=int(listened),
                         position_ms=position, device=device))

    for back in range(days, -1, -1):
        d = today - timedelta(days=back)
        if rnd.random() < 0.06:          # ab und zu ein Tag ohne Musik
            continue
        weekend = d.weekday() >= 5
        december = d.month == 12
        weights = [t["weight"] * (12 if december and t["artist"] == "Kling Glöckchen" else
                                  (0.05 if t["artist"] == "Kling Glöckchen" else 1)) *
                   (1.6 if d.month in (6, 7, 8) and t["artist"] in ("Selva Roja", "Rosa Riviera") else 1) *
                   (0 if back > t["release_back"] else (3 if back > t["release_back"] - 30 else 1))
                   for t in TRACKS]
        sessions = []
        if not weekend:
            sessions.append((7.3, rnd.uniform(25, 45), "Auto (CarPlay)", 0.65))
            sessions.append((13.5, rnd.uniform(60, 180), "Arbeitszimmer-PC", 0.05))
        else:
            sessions.append((10.5, rnd.uniform(40, 120), "Inklang", 0.25))
        sessions.append((19.5 + rnd.uniform(-1, 1), rnd.uniform(30, 150) * (1.3 if weekend else 1),
                         rnd.choice(["Inklang", "Inklang", "iPhone"]), 0.15))
        for hour, minutes, device, p_pod in sessions:
            t = datetime(d.year, d.month, d.day).timestamp() + hour * 3600 + rnd.uniform(-1800, 1800)
            end = t + minutes * 60
            if rnd.random() < p_pod:       # Podcast-Session
                show = rnd.choice([s for s, _, _ in PODCASTS])
                eps = by_show[show]
                e = eps[min(show_progress[show], len(eps) - 1)]
                listened = min(e["duration"], minutes * 60_000)
                pos = int(listened)
                if pos >= e["duration"] - 60_000:
                    show_progress[show] += 1
                    pos = e["duration"]
                add("episode", e, t, listened, device, pos)
                continue
            while t < end:
                tr = rnd.choices(TRACKS, weights)[0]
                skipped = rnd.random() < 0.12
                listened = rnd.uniform(4000, 25000) if skipped else tr["duration"]
                add("track", tr, t, listened, device)
                t += listened / 1000 + 1
    # Zwei angefangene Folgen für "Weiterhören"
    now = time.time()
    for show, frac, hours in [("Zwei Tassen Geschichte", 0.42, 20), ("Technik für Feierabend", 0.71, 50)]:
        e = by_show[show][min(show_progress[show], len(by_show[show]) - 1)]
        add("episode", e, now - hours * 3600, e["duration"] * frac, "iPhone", int(e["duration"] * frac))
    rows = [r for r in rows if r["listened_ms"] >= 5000 and r["started_at"] < now]

    with hist.lock, hist.db:
        hist.db.executemany(
            "INSERT INTO plays(started_at, ended_at, kind, item_key, uri, title, artist, artists, album, duration_ms,"
            " listened_ms, position_ms, device, source) VALUES(:started_at,:ended_at,:kind,:item_key,:uri,:title,"
            ":artist,:artists,:album,:duration_ms,:listened_ms,:position_ms,:device,'live')", rows)
        for i, (name, genres, _) in enumerate(ARTISTS):
            # Die meisten schon nachgeschlagen, ein paar macht der Hintergrund-Thread live
            g = None if i in (6, 9, 13) else __import__("json").dumps(genres)
            hist.db.execute("INSERT OR IGNORE INTO artists(name_key, name, spotify_id, genres, genre_source)"
                            " VALUES(?,?,?,?,?)", (name.lower(), name, f"a{i:02d}", g, "spotify" if g else None))
