"""Auswertungen für die Seiten "Verlauf" und "Statistik"."""
from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from .genres import UNKNOWN, main_genre, main_genre_of
from .history import COUNTED_MS, FINISHED_SLACK_MS, History

MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]
MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
WD_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
LOCAL = "'unixepoch','localtime'"
NO_DEVICE_RECENT = "~recent"     # nachgetragene Songs: Spotify nennt kein Gerät
NO_DEVICE = "~none"
DEVICE_LABEL = {NO_DEVICE_RECENT: "Nachgetragen (Gerät unbekannt)", NO_DEVICE: "Unbekannt"}


# ---------------------------------------------------------------- Zeitraum
def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def period(rng: str, offset: int, first_ts: float | None, today: date | None = None) -> dict:
    today = today or date.today()
    if rng == "week":
        start = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
        end = start + timedelta(days=7)
        last = end - timedelta(days=1)
        same = start.month == last.month
        label = (f"KW {start.isocalendar()[1]}, {start.day}.{'' if same else ' ' + MONTHS[start.month - 1]}"
                 f" bis {last.day}. {MONTHS[last.month - 1]} {last.year}")
        unit = "day"
    elif rng == "month":
        start = _add_months(today.replace(day=1), offset)
        end = _add_months(start, 1)
        label, unit = f"{MONTHS[start.month - 1]} {start.year}", "day"
    elif rng == "year":
        start = date(today.year + offset, 1, 1)
        end = date(start.year + 1, 1, 1)
        label, unit = str(start.year), "month"
    else:
        rng, offset = "all", 0
        first = datetime.fromtimestamp(first_ts).date() if first_ts else today
        end = today + timedelta(days=1)
        span = (end - first).days
        if span > 3 * 365:
            start, unit = date(first.year, 1, 1), "year"
        elif span > 62:
            start, unit = first.replace(day=1), "month"
        else:
            start, unit = first, "day"
        label = "Gesamt"

    buckets = []
    cur = start
    while cur < end:
        if unit == "day":
            nxt = cur + timedelta(days=1)
            key, short = cur.isoformat(), (WD_SHORT[cur.weekday()] if rng == "week" else str(cur.day))
            long = f"{WEEKDAYS[cur.weekday()]}, {cur.day}. {MONTHS[cur.month - 1]}"
        elif unit == "month":
            nxt = _add_months(cur, 1)
            key, short, long = cur.strftime("%Y-%m"), MONTHS_SHORT[cur.month - 1], f"{MONTHS[cur.month - 1]} {cur.year}"
        else:
            nxt = date(cur.year + 1, 1, 1)
            key, short, long = str(cur.year), str(cur.year), str(cur.year)
        buckets.append(dict(key=key, short=short, label=long, future=cur > today))
        cur = nxt

    ts = lambda d: datetime.combine(d, datetime.min.time()).timestamp()  # noqa: E731
    # Tagesschnitt nur über Tage, an denen schon aufgezeichnet wurde
    eff_start = max(start, datetime.fromtimestamp(first_ts).date()) if first_ts else start
    elapsed_days = max(1, (min(end, today + timedelta(days=1)) - eff_start).days)
    return dict(range=rng, offset=offset, label=label, unit=unit, start=ts(start), end=ts(end),
                buckets=buckets, elapsed_days=elapsed_days,
                has_prev=rng != "all" and bool(first_ts) and ts(start) > first_ts,
                has_next=rng != "all" and offset < 0)


# ---------------------------------------------------------------- Statistik
class Stats:
    def __init__(self, hist: History):
        self.h = hist

    def first_ts(self) -> float | None:
        return self.h.query("SELECT MIN(started_at) AS t FROM plays")[0]["t"]

    def _artist_genres(self) -> dict[str, list[str] | None]:
        return {r["name_key"]: (json.loads(r["genres"]) if r["genres"] is not None else None)
                for r in self.h.query("SELECT name_key, genres FROM artists")}

    def overview(self, rng: str = "month", offset: int = 0) -> dict:
        P = period(rng, offset, self.first_ts())
        w, a = "started_at >= ? AND started_at < ?", (P["start"], P["end"])
        q = self.h.query
        fmt = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}[P["unit"]]

        per = {r["k"]: r for r in q(
            f"SELECT strftime('{fmt}', started_at, {LOCAL}) AS k,"
            f" SUM(CASE WHEN kind='track' THEN listened_ms ELSE 0 END) AS music,"
            f" SUM(CASE WHEN kind='episode' THEN listened_ms ELSE 0 END) AS podcast"
            f" FROM plays WHERE {w} GROUP BY k", a)}
        for b in P["buckets"]:
            r = per.get(b["key"])
            b["music_ms"], b["podcast_ms"] = (r["music"], r["podcast"]) if r else (0, 0)

        t = q(f"SELECT COALESCE(SUM(listened_ms),0) AS ms,"
              f" COALESCE(SUM(CASE WHEN kind='episode' THEN listened_ms END),0) AS pod,"
              f" COUNT(CASE WHEN kind='track' AND listened_ms >= {COUNTED_MS} THEN 1 END) AS plays,"
              f" COUNT(CASE WHEN kind='track' THEN 1 END) AS all_tracks,"
              f" COUNT(CASE WHEN kind='track' AND listened_ms < {COUNTED_MS} THEN 1 END) AS skips,"
              f" COUNT(DISTINCT CASE WHEN kind='track' THEN item_key END) AS uniq,"
              f" COUNT(DISTINCT CASE WHEN kind='track' THEN LOWER(artist) END) AS artists,"
              f" COUNT(CASE WHEN kind='episode' THEN 1 END) AS episodes,"
              f" COUNT(DISTINCT date(started_at, {LOCAL})) AS days"
              f" FROM plays WHERE {w}", a)[0]
        totals = dict(ms=t["ms"], music_ms=t["ms"] - t["pod"], podcast_ms=t["pod"], plays=t["plays"],
                      unique_tracks=t["uniq"], unique_artists=t["artists"], episodes=t["episodes"],
                      skip_rate=(t["skips"] / t["all_tracks"]) if t["all_tracks"] else 0,
                      days_active=t["days"], avg_day_ms=t["ms"] / P["elapsed_days"])

        previous = None
        if P["range"] != "all":
            pp = period(P["range"], P["offset"] - 1, self.first_ts())
            pm = q(f"SELECT COALESCE(SUM(listened_ms),0) AS ms FROM plays WHERE {w}", (pp["start"], pp["end"]))[0]["ms"]
            previous = dict(label=pp["label"], ms=pm, days=pp["elapsed_days"])

        filled = [b for b in P["buckets"] if b["music_ms"] + b["podcast_ms"] > 0]
        peak = max(filled, key=lambda b: b["music_ms"] + b["podcast_ms"], default=None)

        top_tracks = [dict(r) for r in q(
            f"SELECT item_key, title, artist, MAX(uri) AS uri, COUNT(CASE WHEN listened_ms >= {COUNTED_MS} THEN 1 END)"
            f" AS plays, SUM(listened_ms) AS ms FROM plays WHERE kind='track' AND {w}"
            f" GROUP BY item_key ORDER BY plays DESC, ms DESC LIMIT 10", a)]
        genres_of = self._artist_genres()
        top_artists = []
        for r in q(f"SELECT MIN(artist) AS artist, COUNT(CASE WHEN listened_ms >= {COUNTED_MS} THEN 1 END) AS plays,"
                   f" SUM(listened_ms) AS ms, COUNT(DISTINCT item_key) AS tracks FROM plays"
                   f" WHERE kind='track' AND {w} AND artist <> '' GROUP BY LOWER(artist) ORDER BY ms DESC LIMIT 10", a):
            g = genres_of.get(r["artist"].lower())
            top_artists.append(dict(r, genre=main_genre(g) if g else None))
        top_albums = [dict(r) for r in q(
            f"SELECT album, MIN(artist) AS artist, COUNT(CASE WHEN listened_ms >= {COUNTED_MS} THEN 1 END) AS plays,"
            f" SUM(listened_ms) AS ms FROM plays WHERE kind='track' AND {w} AND album <> ''"
            f" GROUP BY LOWER(album), LOWER(artist) ORDER BY ms DESC LIMIT 10", a)]
        top_shows = [dict(r) for r in q(
            f"SELECT artist AS show, COUNT(DISTINCT item_key) AS episodes, SUM(listened_ms) AS ms FROM plays"
            f" WHERE kind='episode' AND {w} GROUP BY LOWER(artist) ORDER BY ms DESC LIMIT 10", a)]

        heat = [[0] * 24 for _ in range(7)]
        for r in q(f"SELECT CAST(strftime('%w', started_at, {LOCAL}) AS INT) AS wd,"
                   f" CAST(strftime('%H', started_at, {LOCAL}) AS INT) AS h, SUM(listened_ms) AS ms"
                   f" FROM plays WHERE {w} GROUP BY wd, h", a):
            heat[(r["wd"] + 6) % 7][r["h"]] = r["ms"]
        hours = [sum(heat[d][h] for d in range(7)) for h in range(24)]
        days = [sum(heat[d]) for d in range(7)]

        # Ohne Gerät: vom Pi nachgetragen (Spotify nennt dafür kein Gerät) bzw. aus dem Import
        raw = q(f"SELECT CASE WHEN COALESCE(device,'') <> '' THEN device WHEN source='recent' THEN '{NO_DEVICE_RECENT}'"
                f" ELSE '{NO_DEVICE}' END AS raw, SUM(listened_ms) AS ms FROM plays WHERE {w} GROUP BY raw", a)
        alias, merged = self.device_aliases(), {}
        for r in raw:
            name = self.device_name(r["raw"], alias)
            d = merged.setdefault(name, dict(name=name, ms=0, raw=[], renamed=False))
            d["ms"] += r["ms"] or 0
            d["raw"].append(r["raw"])
            d["renamed"] = d["renamed"] or r["raw"] in alias
        devices = sorted(merged.values(), key=lambda d: -d["ms"])
        for d in devices:
            d["share"] = d["ms"] / totals["ms"] if totals["ms"] else 0
            d["original"] = ", ".join(DEVICE_LABEL.get(x, x) for x in d["raw"]) if d["renamed"] else ""

        disc = q("SELECT item_key, MIN(title) AS title, MIN(artist) AS artist, MIN(started_at) AS first,"
                 " SUM(CASE WHEN started_at >= ? AND started_at < ? THEN 1 ELSE 0 END) AS n"
                 " FROM plays WHERE kind='track' GROUP BY item_key HAVING first >= ? AND first < ?"
                 " ORDER BY n DESC LIMIT 200", (*a, *a))
        discoveries = dict(count=len(disc), items=[dict(title=r["title"], artist=r["artist"], plays=r["n"])
                                                   for r in disc[:5]])

        return dict(period=P, totals=totals, previous=previous,
                    peak=dict(label=peak["label"], ms=peak["music_ms"] + peak["podcast_ms"]) if peak else None,
                    top_tracks=top_tracks, top_artists=top_artists, top_albums=top_albums, top_shows=top_shows,
                    genres=self.genres(P, genres_of), heatmap=heat,
                    best_hour=max(range(24), key=lambda h: hours[h]) if any(hours) else None,
                    best_weekday=WEEKDAYS[max(range(7), key=lambda d: days[d])] if any(days) else None,
                    devices=devices, discoveries=discoveries, streak=self.streaks(P))

    # ------------------------------------------------------------ Tagesvorhersage
    FC_DAYS = 7          # so viele zurückliegende Tage fließen ein (jüngere zählen mehr)
    FC_DECAY = 0.8       # Gewicht pro Tag weiter zurück
    FC_WEEKLY = 0.5      # Anteil „gleicher Wochentag vor einer/zwei Wochen“ an der Vorhersage

    def _hourly_minutes(self, start: datetime, days: int) -> list[list[float]]:
        """Hörminuten je Stunde für `days` Tage ab `start` (lokale Mitternacht). Lange Wiedergaben
        (Podcasts) werden über die Stunden verteilt, in denen sie liefen."""
        t0 = start.timestamp()
        t1 = (start + timedelta(days=days)).timestamp()
        grid = [[0.0] * 24 for _ in range(days)]
        rows = self.h.query("SELECT started_at, listened_ms FROM plays WHERE started_at < ? AND started_at + listened_ms / 1000.0 > ?",
                            (t1, t0))
        for r in rows:
            a = max(r["started_at"], t0)
            b = min(r["started_at"] + (r["listened_ms"] or 0) / 1000.0, t1)
            while a < b:
                dt = datetime.fromtimestamp(a)
                nxt = (dt.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp()
                seg = min(b, nxt) - a
                day = (dt.date() - start.date()).days
                if 0 <= day < days:
                    grid[day][dt.hour] += seg / 60.0
                a += seg if seg > 0 else 1
        return [[min(60.0, v) for v in d] for d in grid]

    def day_forecast(self, now: datetime | None = None) -> dict:
        """Wie viel heute über den Tag voraussichtlich gehört wird – je Stunde.

        Grundlage: die letzten 7 Tage (jüngere stärker gewichtet) und derselbe Wochentag vor einer
        und zwei Wochen. Was heute schon gehört wurde, schiebt den Rest des Tages nach oben oder
        unten (je später am Tag, desto stärker)."""
        now = now or datetime.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        first = self.first_ts()
        lookback = 14
        grid = self._hourly_minutes(today - timedelta(days=lookback), lookback + 1)
        actual = grid[lookback]
        first_day = datetime.fromtimestamp(first).replace(hour=0, minute=0, second=0, microsecond=0) if first else today
        avail = lambda back: today - timedelta(days=back) >= first_day   # noqa: E731  Tag liegt in der Aufzeichnung?

        recent = [(grid[lookback - k], self.FC_DECAY ** (k - 1)) for k in range(1, self.FC_DAYS + 1) if avail(k)]
        weekly = [(grid[lookback - k], w) for k, w in ((7, 2.0), (14, 1.0)) if avail(k)]
        if len(recent) < 3:
            return {"ready": False, "days": len(recent),
                    "reason": "Für eine Vorhersage braucht es mindestens drei Tage Verlauf."}

        def mean(samples):
            tw = sum(w for _, w in samples)
            return [sum(d[h] * w for d, w in samples) / tw for h in range(24)]
        base = mean(recent)
        if weekly:
            wk = mean(weekly)
            base = [(1 - self.FC_WEEKLY) * base[h] + self.FC_WEEKLY * wk[h] for h in range(24)]
        # leicht glätten: eine Stunde früher/später hört man oft genauso
        base = [0.25 * base[max(h - 1, 0)] + 0.5 * base[h] + 0.25 * base[min(h + 1, 23)] for h in range(24)]

        # Spannweite: mittlere Hälfte der einzelnen Tage (25.–75. Perzentil)
        samples = [d for d, _ in recent] + [d for d, _ in weekly]
        def q(vals, p):
            v = sorted(vals); i = p * (len(v) - 1); lo = int(i)
            return v[lo] + (v[min(lo + 1, len(v) - 1)] - v[lo]) * (i - lo)
        sm = lambda v: [0.25 * v[max(h - 1, 0)] + 0.5 * v[h] + 0.25 * v[min(h + 1, 23)] for h in range(24)]   # noqa: E731
        low = sm([q([d[h] for d in samples], .25) for h in range(24)])
        high = [min(60.0, v) for v in sm([q([d[h] for d in samples], .75) for h in range(24)])]

        # heute bisher vs. erwartet bisher → Rest des Tages anpassen
        hnow = now.hour + now.minute / 60
        frac = hnow / 24
        so_far = sum(actual)
        exp_so_far = sum(base[h] for h in range(now.hour)) + base[now.hour] * (now.minute / 60)
        ratio = (so_far + 15) / (exp_so_far + 15)                # +15 Min: ein Song mehr oder weniger kippt nichts
        factor = 1 + (max(0.6, min(1.5, ratio)) - 1) * 0.7 * frac   # vormittags viel gehört heißt nicht automatisch abends viel
        fc = [min(60.0, base[h] * (factor if h >= now.hour else 1)) for h in range(24)]
        rest = fc[now.hour] * (1 - now.minute / 60) + sum(fc[h] for h in range(now.hour + 1, 24))
        expected = so_far + rest

        # wann voraussichtlich am meisten (2-Stunden-Fenster, noch vor uns)
        win = None
        cand = [(fc[h] + fc[h + 1], h) for h in range(now.hour, 23)]
        if cand:
            v, h = max(cand)
            if v >= 6:
                win = {"from": h, "to": h + 2, "minutes": round(v)}

        r1 = lambda xs: [round(x, 1) for x in xs]   # noqa: E731
        return {"ready": True, "now": round(hnow, 3), "weekday": WEEKDAYS[now.weekday()],
                "actual": r1(actual), "forecast": r1(fc), "typical": r1(base), "low": r1(low), "high": r1(high),
                "so_far_ms": round(so_far * 60000), "expected_ms": round(expected * 60000),
                "typical_ms": round(sum(base) * 60000), "factor": round(factor, 2), "peak": win,
                "days": len(recent), "weeks": len(weekly)}

    def day_profile(self, rng: str = "month", offset: int = 0, now: datetime | None = None) -> dict:
        """Ein durchschnittlicher Tag im gewählten Zeitraum: Hörminuten je Stunde, dazu die übliche
        Spanne (mittlere Hälfte der Tage) und Werktage/Wochenende getrennt. Heute zählt nicht mit,
        solange der Tag noch läuft – sonst sähen die Abendstunden zu leer aus."""
        now = now or datetime.now()
        today = now.date()
        first = self.first_ts()
        P = period(rng, offset, first, today)
        start = datetime.fromtimestamp(P["start"]).date()
        if first:
            start = max(start, datetime.fromtimestamp(first).date())
        end = min(datetime.fromtimestamp(P["end"]).date(), today)      # exklusiv: heute läuft noch
        days = (end - start).days
        base = {"range": P["range"], "offset": P["offset"], "label": P["label"]}
        if days < 1:
            return {**base, "ready": False, "days": 0,
                    "reason": "In diesem Zeitraum gibt es noch keinen abgeschlossenen Tag."}
        grid = self._hourly_minutes(datetime.combine(start, datetime.min.time()), days)
        dates = [start + timedelta(days=i) for i in range(days)]

        def q(vals, p):
            v = sorted(vals); i = p * (len(v) - 1); lo = int(i)
            return v[lo] + (v[min(lo + 1, len(v) - 1)] - v[lo]) * (i - lo)
        sm = lambda v: [0.25 * v[max(h - 1, 0)] + 0.5 * v[h] + 0.25 * v[min(h + 1, 23)] for h in range(24)]   # noqa: E731
        avg_of = lambda rows: [sum(d[h] for d in rows) / len(rows) for h in range(24)] if rows else None   # noqa: E731
        r1 = lambda xs: [round(x, 1) for x in xs] if xs is not None else None   # noqa: E731

        avg = avg_of(grid)
        low = sm([q([d[h] for d in grid], .25) for h in range(24)]) if days >= 4 else None
        high = [min(60.0, v) for v in sm([q([d[h] for d in grid], .75) for h in range(24)])] if days >= 4 else None
        wd = [d for d, dt in zip(grid, dates) if dt.weekday() < 5]
        we = [d for d, dt in zip(grid, dates) if dt.weekday() >= 5]
        split = bool(wd) and bool(we) and days >= 7

        cand = [(avg[h] + avg[h + 1], h) for h in range(23)]
        v, h = max(cand)
        peak = {"from": h, "to": h + 2, "minutes": round(v)} if v >= 3 else None
        return {**base, "ready": True, "days": days, "from": start.isoformat(), "to": (end - timedelta(days=1)).isoformat(),
                "today_excluded": datetime.fromtimestamp(P["start"]).date() <= today < datetime.fromtimestamp(P["end"]).date(),
                "avg": r1(avg), "low": r1(low), "high": r1(high),
                "weekday": r1(avg_of(wd)) if split else None, "weekend": r1(avg_of(we)) if split else None,
                "weekday_days": len(wd), "weekend_days": len(we),
                "avg_day_ms": round(sum(avg) * 60000),
                "weekday_ms": round(sum(avg_of(wd)) * 60000) if split else None,
                "weekend_ms": round(sum(avg_of(we)) * 60000) if split else None,
                "peak": peak}

    def genres(self, P: dict, genres_of=None) -> dict:
        genres_of = genres_of if genres_of is not None else self._artist_genres()
        main_ms: Counter[str] = Counter()
        main_tracks: Counter[str] = Counter()
        main_artists: dict[str, list[str]] = defaultdict(list)
        sub_ms: dict[str, Counter[str]] = defaultdict(Counter)
        pending_ms = 0
        for r in self.h.query("SELECT MIN(artist) AS artist, SUM(listened_ms) AS ms, COUNT(DISTINCT item_key) AS n"
                              " FROM plays WHERE kind='track' AND started_at >= ? AND started_at < ?"
                              " GROUP BY LOWER(artist)", (P["start"], P["end"])):
            g = genres_of.get((r["artist"] or "").lower())
            if g is None:
                pending_ms += r["ms"]
            m = main_genre(g or [])
            main_ms[m] += r["ms"]
            main_tracks[m] += r["n"]
            main_artists[m].append(r["artist"])
            subs = [x for x in (g or []) if main_genre_of(x) == m] or (g or [])[:1]
            for s in subs:
                sub_ms[m][s] += r["ms"] / len(subs)
        total = sum(main_ms.values())
        known = total - main_ms.get(UNKNOWN, 0)
        items = []
        for m, ms in main_ms.most_common():
            items.append(dict(name=m, ms=ms, tracks=main_tracks[m], artists=len(main_artists[m]),
                              share=(ms / known) if (known and m != UNKNOWN) else None,
                              share_total=ms / total if total else 0,
                              sub=[dict(name=s, ms=v) for s, v in sub_ms[m].most_common(6)]))
        return dict(items=items, known_share=known / total if total else 0,
                    pending_share=pending_ms / total if total else 0)

    def genre_detail(self, name: str, rng: str, offset: int) -> dict:
        P = period(rng, offset, self.first_ts())
        genres_of = self._artist_genres()
        def in_genre(artist: str) -> bool:  # noqa: E306
            return main_genre(genres_of.get((artist or "").lower()) or []) == name
        tracks, artists = [], Counter()
        for r in self.h.query(
                f"SELECT item_key, MIN(title) AS title, MIN(artist) AS artist, MAX(uri) AS uri,"
                f" COUNT(CASE WHEN listened_ms >= {COUNTED_MS} THEN 1 END) AS plays, SUM(listened_ms) AS ms"
                f" FROM plays WHERE kind='track' AND started_at >= ? AND started_at < ? GROUP BY item_key"
                f" ORDER BY plays DESC, ms DESC", (P["start"], P["end"])):
            if in_genre(r["artist"]):
                artists[r["artist"]] += r["ms"]
                if len(tracks) < 50:
                    tracks.append(dict(r))
        return dict(name=name, label=P["label"], tracks=tracks,
                    artists=[dict(name=k, ms=v) for k, v in artists.most_common(12)])

    def streaks(self, P: dict) -> dict:
        days = sorted({date.fromisoformat(r["d"]) for r in self.h.query(
            f"SELECT DISTINCT date(started_at, {LOCAL}) AS d FROM plays")})
        sset = set(days)
        cur, d = 0, date.today()
        if d not in sset:
            d -= timedelta(days=1)
        while d in sset:
            cur += 1
            d -= timedelta(days=1)
        lo, hi = datetime.fromtimestamp(P["start"]).date(), datetime.fromtimestamp(P["end"]).date()
        best = run = 0
        prev = None
        for d in days:
            if not (lo <= d < hi):
                continue
            run = run + 1 if prev and d - prev == timedelta(days=1) else 1
            best, prev = max(best, run), d
        return dict(current=cur, longest=best)

    # ------------------------------------------------------------ Verlauf
    # ------------------------------------------------------------ Geräte umbenennen
    def device_aliases(self) -> dict[str, str]:
        try:
            return json.loads(self.h.get("device_aliases") or "{}")
        except ValueError:
            return {}

    def set_device_alias(self, raw: str, name: str) -> None:
        al = self.device_aliases()
        name = (name or "").strip()[:60]
        if name and name != DEVICE_LABEL.get(raw, raw):
            al[raw] = name
        else:
            al.pop(raw, None)
        self.h.set("device_aliases", json.dumps(al, ensure_ascii=False))

    @staticmethod
    def device_name(raw: str, alias: dict) -> str:
        return alias.get(raw) or DEVICE_LABEL.get(raw, raw)

    def recent(self, before: float | None = None, limit: int = 60, kind: str = "", q: str = "") -> list[dict]:
        sql, args = "SELECT * FROM plays WHERE started_at < ?", [before or time.time() + 60]
        if kind in ("track", "episode"):
            sql += " AND kind = ?"
            args.append(kind)
        if q:
            sql += " AND (title LIKE ? OR artists LIKE ? OR album LIKE ?)"
            args += [f"%{q}%"] * 3
        sql += " ORDER BY started_at DESC LIMIT ?"
        args.append(max(1, min(200, limit)))
        out, alias = [], self.device_aliases()
        for r in self.h.query(sql, args):
            d = dict(r)
            d["skipped"] = d["kind"] == "track" and d["listened_ms"] < COUNTED_MS
            d["finished"] = bool(d["kind"] == "episode" and d["duration_ms"] and d["position_ms"] is not None
                                 and d["position_ms"] >= d["duration_ms"] - FINISHED_SLACK_MS)
            if d.get("device"):
                d["device"] = self.device_name(d["device"], alias)
            out.append(d)
        return out

    def resume(self, days: int = 60) -> list[dict]:
        """Angefangene Podcast-Folgen (jeweils der letzte Stand).

        Der Pi sieht nur, was er selbst mitbekommt. Wer eine Folge woanders zu Ende hört (Auto, Pi aus),
        dessen Folge bliebe sonst ewig „angefangen“. Darum zählt auch, was Spotify selbst zum Stand sagt
        (episode_states, von der Webapp nachgefragt), und man kann Folgen von Hand als fertig markieren."""
        rows = self.h.query(
            "SELECT p.* FROM plays p JOIN (SELECT item_key, MAX(ended_at) AS m FROM plays WHERE kind='episode'"
            " GROUP BY item_key) l ON p.item_key = l.item_key AND p.ended_at = l.m"
            " WHERE p.kind='episode' AND p.position_ms IS NOT NULL AND p.duration_ms > 0"
            " AND p.position_ms < p.duration_ms - ? AND p.ended_at > ? AND p.uri IS NOT NULL"
            " ORDER BY p.ended_at DESC LIMIT 20", (FINISHED_SLACK_MS, time.time() - days * 86400))
        hidden, states = self._kv_json("resume_hidden"), self.episode_states()
        try:     # Neuheiten-Abgleich kennt den Spotify-Stand neuer Folgen schon (alle 12 Stunden)
            done = {r["uri"] for r in self.h.query("SELECT uri FROM new_episodes WHERE fully_played = 1")}
        except Exception:
            done = set()
        out = []
        for r in rows:
            d = dict(r)
            if hidden.get(d["item_key"], 0) >= d["ended_at"] or d["uri"] in done:
                continue
            st = states.get(d["uri"].rsplit(":", 1)[-1])
            if st and st["at"] >= d["ended_at"]:
                if st["done"]:
                    continue
                if st["pos"] > d["position_ms"]:          # woanders weitergehört
                    d["position_ms"] = st["pos"]
                    if d["position_ms"] >= d["duration_ms"] - FINISHED_SLACK_MS:
                        continue
            out.append(d)
        return out[:8]

    def _kv_json(self, key: str) -> dict:
        try:
            return json.loads(self.h.get(key) or "{}")
        except ValueError:
            return {}

    def episode_states(self) -> dict:
        return self._kv_json("episode_states")

    def set_episode_state(self, episode_id: str, done: bool, pos: int) -> None:
        st = self.episode_states()
        st[episode_id] = dict(done=bool(done), pos=int(pos or 0), at=time.time())
        if len(st) > 200:                                    # nur die neuesten aufheben
            st = dict(sorted(st.items(), key=lambda kv: kv[1]["at"])[-200:])
        self.h.set("episode_states", json.dumps(st))

    def hide_resume(self, item_key: str) -> None:
        hid = self._kv_json("resume_hidden")
        hid[item_key] = time.time()
        self.h.set("resume_hidden", json.dumps(dict(sorted(hid.items(), key=lambda kv: kv[1])[-200:])))

    # ------------------------------------------------------------ Bühne: Fakten zum laufenden Song
    def track_facts(self, item_id: str) -> dict:
        """Wie oft gehört, wann zuerst, Platz im aktuellen Monat, heute (nur gezählte Wiedergaben)."""
        q = self.h.query
        row = q("SELECT COUNT(*) AS n, MIN(started_at) AS first, MAX(started_at) AS last FROM plays"
                " WHERE kind='track' AND item_key=? AND listened_ms >= ?", (item_id, COUNTED_MS))[0]
        out = dict(plays=row["n"] or 0, first=row["first"], last=row["last"], rank=None, today=0, month="")
        if not out["plays"]:
            return out
        now = datetime.now()
        start = datetime(now.year, now.month, 1).timestamp()
        today = datetime(now.year, now.month, now.day).timestamp()
        out["month"] = MONTHS[now.month - 1]
        out["today"] = q("SELECT COUNT(*) AS n FROM plays WHERE kind='track' AND item_key=? AND listened_ms >= ?"
                         " AND started_at >= ?", (item_id, COUNTED_MS, today))[0]["n"]
        ranks = q("SELECT item_key, COUNT(*) AS n FROM plays WHERE kind='track' AND listened_ms >= ? AND started_at >= ?"
                  " GROUP BY item_key ORDER BY n DESC LIMIT 100", (COUNTED_MS, start))
        for i, r in enumerate(ranks, 1):
            if r["item_key"] == item_id:
                out["rank"] = i
                break
        return out

    # ------------------------------------------------------------ Rückblick
    def wrapped(self, rng: str = "year", offset: int = 0) -> dict:
        o = self.overview(rng, offset)
        P, T = o["period"], o["totals"]
        a, q = (P["start"], P["end"]), self.h.query
        first = q("SELECT title, artist, started_at FROM plays WHERE kind='track' AND started_at >= ? AND started_at < ?"
                  " ORDER BY started_at LIMIT 1", a)
        rep = q(f"SELECT MIN(title) AS title, MIN(artist) AS artist, date(started_at, {LOCAL}) AS d, COUNT(*) AS n"
                f" FROM plays WHERE kind='track' AND listened_ms >= {COUNTED_MS} AND started_at >= ? AND started_at < ?"
                f" GROUP BY item_key, d ORDER BY n DESC LIMIT 1", a)
        new_artists = q("SELECT COUNT(*) AS n FROM (SELECT LOWER(artist) AS x, MIN(started_at) AS f FROM plays"
                        " WHERE kind='track' AND artist <> '' GROUP BY x HAVING f >= ? AND f < ?)", a)[0]["n"]
        music = T["music_ms"] or 1
        top_artist_share = (o["top_artists"][0]["ms"] / music) if o["top_artists"] else 0
        known = [g for g in o["genres"]["items"] if g["share"] is not None]
        traits = self._traits(o)
        prev = o["previous"]
        prev_avg = (prev["ms"] / prev["days"]) if prev and prev["ms"] else None   # fair: pro Tag vergleichen
        return dict(
            period=P, totals=T, previous=prev, minutes=round(T["ms"] / 60000),
            change=((T["avg_day_ms"] - prev_avg) / prev_avg) if prev_avg else None,
            top_tracks=o["top_tracks"][:5], top_artists=o["top_artists"][:5], top_shows=o["top_shows"][:3],
            top_albums=o["top_albums"][:3], genres=known[:5], top_artist_share=top_artist_share,
            first=dict(first[0]) if first else None,
            repeat=dict(title=rep[0]["title"], artist=rep[0]["artist"], n=rep[0]["n"],
                        day=self._day_label(rep[0]["d"])) if rep and rep[0]["n"] >= 3 else None,
            peak=o["peak"], streak=o["streak"], new_artists=new_artists, discoveries=o["discoveries"]["count"],
            best_hour=o["best_hour"], best_weekday=o["best_weekday"], devices=o["devices"][:3], traits=traits,
            type=" & ".join(t["name"] for t in traits[:2]) if traits else None,
        )

    @staticmethod
    def _day_label(iso: str) -> str:
        d = date.fromisoformat(iso)
        return f"{WEEKDAYS[d.weekday()]}, {d.day}. {MONTHS[d.month - 1]}"

    @staticmethod
    def _traits(o: dict) -> list[dict]:
        """Dein Hörtyp – aus Uhrzeiten, Entdeckungen, Podcasts und Skips abgeleitet."""
        T, out = o["totals"], []
        heat = o["heatmap"]
        if T["ms"] <= 0:
            return out
        by_hour = [sum(heat[d][h] for d in range(7)) for h in range(24)]
        tot = sum(by_hour) or 1
        share = lambda hs: sum(by_hour[h] for h in hs) / tot  # noqa: E731
        night, morning, evening = share(list(range(22, 24)) + list(range(0, 4))), share(range(5, 10)), share(range(18, 22))
        work = sum(heat[d][h] for d in range(5) for h in range(9, 17)) / tot
        weekend = sum(sum(heat[d]) for d in (5, 6)) / tot
        cands = [
            (night, 0.18, "Nachteule", f"{round(night * 100)} % deiner Hörzeit liegen zwischen 22 und 4 Uhr."),
            (morning, 0.22, "Frühaufsteher", f"{round(morning * 100)} % hörst du morgens zwischen 5 und 10 Uhr."),
            (work, 0.40, "Büro-Soundtrack", f"{round(work * 100)} % laufen werktags zwischen 9 und 17 Uhr."),
            (evening, 0.35, "Feierabend-Hörer", f"{round(evening * 100)} % hörst du abends zwischen 18 und 22 Uhr."),
            (weekend, 0.40, "Wochenend-Hörer", f"{round(weekend * 100)} % deiner Hörzeit fallen aufs Wochenende."),
        ]
        best = max(cands, key=lambda c: c[0] / c[1])
        if best[0] >= best[1]:
            out.append(dict(name=best[2], text=best[3]))
        uniq = T["unique_tracks"] or 1
        disc = o["discoveries"]["count"] / uniq
        if disc >= 0.35:
            out.append(dict(name="Entdecker", text=f"{round(disc * 100)} % deiner Songs hast du zum ersten Mal gehört."))
        elif disc <= 0.12 and T["plays"] >= 50:
            out.append(dict(name="Treue Seele", text=f"Nur {round(disc * 100)} % neue Songs, du bleibst deinen Lieblingen treu."))
        pod = T["podcast_ms"] / T["ms"]
        if pod >= 0.35:
            out.append(dict(name="Podcast-Fan", text=f"{round(pod * 100)} % deiner Hörzeit gehören Podcasts."))
        if T["skip_rate"] >= 0.25:
            out.append(dict(name="Ungeduldig", text=f"{round(T['skip_rate'] * 100)} % der Songs hast du übersprungen."))
        elif T["skip_rate"] <= 0.06 and T["plays"] >= 50:
            out.append(dict(name="Geduldig", text=f"Nur {round(T['skip_rate'] * 100)} % übersprungen, du hörst Songs zu Ende."))
        return out


def weekly_recap(stats: Stats, offset: int = 0) -> dict:
    """Kompakte Wochenzusammenfassung für das Display (Sonntags-Rückblick)."""
    o = stats.overview("week", offset)
    T, P = o["totals"], o["period"]
    known = [g for g in o["genres"]["items"] if g["share"] is not None]
    tt = o["top_tracks"][0] if o["top_tracks"] else None
    ta = o["top_artists"][0] if o["top_artists"] else None
    prev = o["previous"]
    delta = ((T["ms"] - prev["ms"]) / prev["ms"]) if prev and prev["ms"] else None
    disc = o["discoveries"]["count"]
    return dict(
        week=datetime.fromtimestamp(P["start"]).isocalendar()[1],
        ms=T["ms"], plays=T["plays"], unique=T["unique_tracks"], skip_rate=T["skip_rate"], delta=delta,
        days=[(WD_SHORT[i], b["music_ms"] + b["podcast_ms"]) for i, b in enumerate(P["buckets"])],
        top_track=f"{tt['title']} – {tt['artist']} ({tt['plays']}×)" if tt else None,
        top_artist=f"{ta['artist']} ({round(ta['ms'] / 3.6e6, 1):g} Std)".replace(".", ",") if ta else None,
        top_genre=f"{known[0]['name']} ({round(known[0]['share'] * 100)} %)" if known else None,
        discoveries=f"{disc} {'Song' if disc == 1 else 'Songs'} zum ersten Mal gehört" if disc else None,
    )
