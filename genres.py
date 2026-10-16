"""Genres: Hauptgenre-Zuordnung und Nachladen im Hintergrund (Spotify, sonst MusicBrainz)."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter

log = logging.getLogger(__name__)

# Reihenfolge zählt: der erste Treffer gewinnt. Muster sind reguläre Ausdrücke mit Wortgrenzen,
# "\w*" erlaubt Endungen ("electro\w*" passt auf "electronic" und "electropop").
MAIN_GENRES: list[tuple[str, tuple[str, ...]]] = [
    ("Weihnachtsmusik", ("christmas", "weihnacht\\w*", "xmas", "holiday")),
    ("Hörbuch & Comedy", ("comedy", "kabarett", "hörbuch", "audiobook", "spoken word", "hörspiel", "hoerspiel")),
    ("Kinder", ("children\\w*", "kinder\\w*", "nursery")),
    ("Klassik", ("classical", "klassik", "baroque", "orchestra\\w*", "opera", "oper", "symphon\\w*", "chamber",
                 "early music", "choral", "romantic era", "minimalism")),
    ("Soundtrack", ("soundtrack", "score", "filmmusik", "video game music", "anime", "musicals?", "show tunes")),
    ("Jazz", ("jazz\\w*", "bebop", "swing", "big band", "bossa nova")),
    ("Blues", ("blues",)),
    ("Metal", ("\\w*metal\\w*", "deathcore", "grindcore", "djent")),
    ("Hip-Hop", ("emo rap", "hip ?-?hop", "rap", "\\w*rap", "trap", "drill", "grime", "boom bap", "phonk")),
    ("Punk", ("\\w*punk", "hardcore punk", "emo", "screamo", "skate punk")),
    ("Latin", ("latin\\w*", "reggaeton", "salsa", "bachata", "cumbia", "urbano", "flamenco", "samba",
               "sertanejo", "corridos?", "tango", "bolero")),
    ("Elektronisch", ("electro\\w*", "edm", "\\w*house", "techno", "trance", "dubstep", "drum and bass",
                      "drum ?& ?bass", "dnb", "ambient", "idm", "synth\\w*", "hardstyle", "breakbeat",
                      "uk garage", "downtempo", "chillout", "lo-?fi", "big room", "eurodance", "electronica")),
    ("R&B & Soul", ("r&b", "rnb", "\\w*soul", "funk", "motown", "gospel", "disco")),
    ("Reggae", ("reggae", "dancehall", "dub", "ska", "afrobeats?", "amapiano", "roots")),
    ("Schlager & Volksmusik", ("\\w*schlager", "volksmusik", "volkstümlich\\w*", "oktoberfest", "après-ski",
                               "apres ski", "ballermann", "neue deutsche welle", "ndw")),
    ("Country & Folk", ("country", "\\w*folk", "americana", "bluegrass", "singer-songwriter", "liedermacher",
                        "cantautor\\w*", "celtic")),
    ("Indie & Alternative", ("indie\\w*", "alternative\\w*", "shoegaze", "dream pop", "post-punk", "grunge",
                             "britpop", "bedroom pop")),
    ("Rock", ("\\w*rock\\w*", "psychedelic", "progressive", "new wave")),
    ("Pop", ("\\w*pop", "boy band", "girl group", "chanson", "adult contemporary", "eurovision", "dance")),
    ("World", ("world", "arabic", "turkish", "bollywood", "indian", "african", "balkan", "greek", "persian",
               "klezmer", "fado")),
]
_PATTERNS = [(m, re.compile(r"(?<!\w)(?:" + "|".join(keys) + r")(?!\w)", re.I)) for m, keys in MAIN_GENRES]
UNKNOWN = "Ohne Genre-Angabe"


def main_genre_of(genre: str) -> str | None:
    for main, pat in _PATTERNS:
        if pat.search(genre):
            return main
    return None


def main_genre(genres: list[str]) -> str:
    """Hauptgenre eines Künstlers: häufigste Zuordnung, die vorderen Genres zählen mehr."""
    if not genres:
        return UNKNOWN
    score: Counter[str] = Counter()
    for i, g in enumerate(genres):
        m = main_genre_of(g)
        if m:
            score[m] += 1.0 / (1 + 0.3 * i)
    return score.most_common(1)[0][0] if score else "Sonstiges"


# ------------------------------------------------------------------ MusicBrainz
_MB = "https://musicbrainz.org/ws/2"
_UA = "spotify-eink/1.0 (Raspberry Pi E-Ink Display; https://github.com/)"
_mb_lock = threading.Lock()
_mb_last = 0.0


def _mb_get(path: str, params: dict) -> dict:
    global _mb_last
    with _mb_lock:  # MusicBrainz erlaubt höchstens 1 Anfrage pro Sekunde
        wait = 1.1 - (time.time() - _mb_last)
        if wait > 0:
            time.sleep(wait)
        url = f"{_MB}/{path}?{urllib.parse.urlencode({**params, 'fmt': 'json'})}"
        req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        finally:
            _mb_last = time.time()


def musicbrainz_genres(name: str) -> list[str]:
    q = f'artist:"{name}"'
    res = _mb_get("artist", {"query": q, "limit": 3})
    cands = [a for a in res.get("artists") or [] if int(a.get("score") or 0) >= 90]
    if not cands:
        return []
    exact = [a for a in cands if a.get("name", "").lower() == name.lower()]
    a = (exact or cands)[0]
    det = _mb_get(f"artist/{a['id']}", {"inc": "genres"})
    genres = [g["name"] for g in sorted(det.get("genres") or [], key=lambda g: -int(g.get("count") or 0))]
    if not genres:  # Ersatz: Tags, die nach Genre aussehen
        tags = sorted(a.get("tags") or [], key=lambda t: -int(t.get("count") or 0))
        genres = [t["name"] for t in tags if main_genre_of(t["name"])]
    return genres[:8]


class Enricher(threading.Thread):
    """Schlägt im Hintergrund Genres nach – meistgehörte Künstler zuerst, gedrosselt."""

    def __init__(self, hist, sp, interval: float = 3.0, mb_lookup=musicbrainz_genres):
        super().__init__(name="genres", daemon=True)
        self.h, self.sp, self.interval, self.mb = hist, sp, interval, mb_lookup

    def pending(self) -> int:
        return self.h.query("SELECT COUNT(*) AS n FROM artists WHERE genres IS NULL")[0]["n"]

    def run(self) -> None:
        time.sleep(10)
        while True:
            try:
                did = self.step()
            except Exception as e:
                log.warning("Genre-Nachschlagen: %s", e)
                did = True
                time.sleep(30)
            time.sleep(self.interval if did else 300)

    def step(self) -> bool:
        rows = self.h.query(
            "SELECT a.name_key, a.name, a.spotify_id FROM artists a "
            "LEFT JOIN (SELECT LOWER(artist) AS k, SUM(listened_ms) AS ms FROM plays "
            "           WHERE kind='track' GROUP BY LOWER(artist)) p ON p.k = a.name_key "
            "WHERE a.genres IS NULL ORDER BY COALESCE(p.ms,0) DESC LIMIT 1")
        if not rows:
            return False
        r = rows[0]
        genres, source = [], ""
        # Zuerst MusicBrainz (kostenlos), Spotify nur als Ersatz – jede Spotify-Anfrage
        # zählt gegen das Tageskontingent der App.
        if self.mb:
            try:
                genres, source = self.mb(r["name"]), "musicbrainz"
            except Exception as e:
                log.info("MusicBrainz für %s nicht erreichbar: %s", r["name"], e)
                return True  # später nochmal
        if not genres and r["spotify_id"]:
            try:
                genres, source = self.sp.artist_genres(r["spotify_id"]), "spotify"
            except Exception as e:
                log.debug("Spotify-Genres für %s: %s", r["name"], e)
                if getattr(e, "until", None):
                    time.sleep(min(3600, max(60, e.until - time.time())))
                    return True  # Spotify-Pause: später nochmal statt "keine Genres" zu speichern
        self.h.execute("UPDATE artists SET genres=?, genre_source=?, fetched_at=? WHERE name_key=?",
                       (json.dumps(genres, ensure_ascii=False), source or "none", time.time(), r["name_key"]))
        log.debug("Genres %s: %s", r["name"], genres)
        return True
