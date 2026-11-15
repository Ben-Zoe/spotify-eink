"""WLAN-Qualität im Blick: einmal pro Minute Signalstärke, Datenrate und Paketverlust zum Router messen.

Die System-Seite zeigt daraus den Verlauf der letzten 24 Stunden und warnt, bevor die Musik hakt.
Gespeichert wird nur alle 10 Minuten (schont die SD-Karte), in cache/wlan.json.
"""
from __future__ import annotations

import collections
import json
import logging
import math
import random
import re
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)

KEEP = 24 * 60            # 24 h im Minutentakt
SAVE_EVERY = 600
LEVELS = ((-55, "sehr gut"), (-65, "gut"), (-72, "mäßig"), (-80, "schwach"))


def level(dbm: float | None) -> str:
    if dbm is None:
        return "nicht verbunden"
    for limit, name in LEVELS:
        if dbm >= limit:
            return name
    return "sehr schwach"


def _gateway() -> str | None:
    try:
        for ln in Path("/proc/net/route").read_text().splitlines()[1:]:
            p = ln.split()
            if len(p) > 2 and p[1] == "00000000" and p[2] != "00000000":
                g = int(p[2], 16)
                return ".".join(str((g >> s) & 255) for s in (0, 8, 16, 24))
    except (OSError, ValueError):
        pass
    return None


def _ping(host: str) -> tuple[float | None, float | None]:
    """Paketverlust (%) und mittlere Antwortzeit (ms) bei 5 Pings."""
    try:
        r = subprocess.run(["ping", "-n", "-q", "-c", "5", "-i", "0.2", "-W", "1", host],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    m = re.search(r"([\d.]+)% packet loss", r.stdout)
    rtt = re.search(r"= [\d.]+/([\d.]+)/", r.stdout)
    return (float(m.group(1)) if m else None), (float(rtt.group(1)) if rtt else None)


def _bitrate(iface: str) -> float | None:
    try:
        out = subprocess.run(["iw", "dev", iface, "link"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"tx bitrate:\s*([\d.]+)", out)
    return float(m.group(1)) if m else None


def measure() -> list | None:
    """[Zeit, dBm, Verlust %, Antwortzeit ms, Datenrate MBit/s] – None ohne WLAN-Schnittstelle."""
    if not Path("/sys/class/net/wlan0").exists():
        return None
    from .sysinfo import _wifi
    w = _wifi()
    dbm = w["dbm"] if w and w.get("dbm") else None
    gw = _gateway()
    loss, rtt = _ping(gw) if gw else (None, None)
    if dbm is None and loss is None:
        loss = 100.0                       # nicht verbunden
    return [round(time.time()), dbm, loss, rtt, _bitrate(w["interface"]) if w else None]


class WlanLog:
    def __init__(self, path: Path, demo: bool = False):
        self.path, self.demo = path, demo
        self.samples: collections.deque = collections.deque(maxlen=KEEP)
        self._saved = time.time()
        try:
            data = json.loads(path.read_text())
            cut = time.time() - KEEP * 60
            self.samples.extend(s for s in data if isinstance(s, list) and len(s) == 5 and s[0] > cut)
        except (OSError, ValueError):
            pass
        if demo and not self.samples:
            self._seed()

    def tick(self) -> None:
        s = self._demo_sample(time.time()) if self.demo else measure()
        if s is None:
            return
        self.samples.append(s)
        if time.time() - self._saved >= SAVE_EVERY:
            self.save()

    def save(self) -> None:
        self._saved = time.time()
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(list(self.samples), separators=(",", ":")))
            tmp.replace(self.path)
        except OSError:
            log.debug("WLAN-Verlauf nicht gespeichert", exc_info=True)

    # ------------------------------------------------------------ Auswertung
    def summary(self, outages: list[dict] | None = None) -> dict:
        now = time.time()
        s = list(self.samples)
        hour = [x for x in s if x[0] > now - 3600]
        def avg(rows, i):
            v = [r[i] for r in rows if r[i] is not None]
            return round(sum(v) / len(v), 1) if v else None
        cur = s[-1] if s else None
        sig = avg(hour, 1) if hour else None
        loss = avg(hour, 2) if hour else None
        # Verlauf in 10-Minuten-Stücken: mittleres Signal, schlechtester Paketverlust
        series, bucket = [], {}
        for r in s:
            bucket.setdefault(int(r[0] // 600), []).append(r)
        for k in sorted(bucket):
            rows = bucket[k]
            losses = [r[2] for r in rows if r[2] is not None]
            series.append([k * 600, avg(rows, 1), round(max(losses), 1) if losses else None])
        cut = now - 7 * 86400
        week = [o for o in (outages or []) if (o.get("end") or o.get("last") or o["start"]) > cut]
        online_now = bool(cur) and cur[2] is not None and cur[2] < 100

        def end_of(o):
            if o.get("end"):
                return o["end"]
            # noch offen: läuft nur dann noch, wenn das WLAN gerade wirklich weg ist
            return now if not online_now else (o.get("last") or o["start"])
        down = sum(max(0, min(end_of(o), now) - max(o["start"], cut)) for o in week)
        tips = []
        if sig is not None and sig < -72:
            tips.append("weak")
        if loss is not None and loss >= 3:
            tips.append("loss")
        recent = [o for o in week if o["start"] > now - 2 * 86400]
        if len(week) >= 2 and (recent or (sig is not None and sig < -65)):
            evening = [o for o in week if 17 <= time.localtime(o["start"]).tm_hour <= 21]
            if len(evening) >= 2 and len(evening) >= len(week) / 2:
                tips.append("evening")
        return {"now": cur and {"t": cur[0], "dbm": cur[1], "loss": cur[2], "rtt": cur[3], "bitrate": cur[4]},
                "signal_1h": sig, "loss_1h": loss, "level": level(sig if sig is not None else (cur[1] if cur else None)),
                "series": series, "outages_7d": len(week), "down_7d_s": round(down), "tips": tips, "samples": len(s)}

    # ------------------------------------------------------------ Demo
    def _demo_sample(self, t: float) -> list:
        lt = time.localtime(t)
        h = lt.tm_hour + lt.tm_min / 60
        dbm = -74 + 3 * math.sin(h / 24 * 2 * math.pi) + random.uniform(-2, 2) - (5 if 18 <= h < 20 else 0)
        loss = max(0.0, random.gauss(2, 2)) + (25 if 18.5 <= h < 18.7 else 0)
        return [round(t), round(dbm), round(min(loss, 100), 1), round(random.uniform(4, 14), 1), random.choice([26.0, 39.0, 58.5])]

    def _seed(self) -> None:
        now = time.time()
        for i in range(KEEP, 0, -1):
            self.samples.append(self._demo_sample(now - i * 60))
