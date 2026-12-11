"""Konfiguration und gemeinsamer Zustand (Display-Schleife <-> Webapp)."""
from __future__ import annotations

import collections
import io
import json
import logging
import os
import re
import socket
import threading
import time
import tomllib
from datetime import datetime
from datetime import time as dtime
from pathlib import Path

from .model import NowPlaying, QueueItem

log = logging.getLogger("spotify-eink")

APP_DIR = Path(__file__).resolve().parents[1]
SETTINGS_FILE = APP_DIR / "settings.json"
DEFAULTS = {
    "spotify": {"redirect_uri": "http://127.0.0.1:8888/callback",
                "cache_path": str(APP_DIR / ".spotify_cache"),
                "background_per_hour": 20},   # Anfragen/Stunde für Neuheiten, Genres usw. (Tageskontingent!)
    "display": {"model": "epd4in2_V2", "enabled": True, "picture": False, "picture_fit": "fill", "layout": "klassisch",
                "rotate": 0, "partial_refresh": True,
                "full_refresh_every": 10},
    "behaviour": {"refresh_seconds": 60, "poll_seconds": 30, "idle_poll_seconds": 120, "sleep_after_minutes": 5,
                  "queue_length": 3, "show_cover": True, "show_qr": True,
                  "cover_style": "atkinson"},
    "night": {"enabled": True, "start": "22:00", "end": "08:00", "show_music": False},
    "weekly": {"enabled": True, "weekday": 6, "start": "15:00", "end": "22:00"},
    "playlists": {"auto_sync": True, "sync_time": "04:00", "enabled": ["top30", "classics", "forgotten", "new", "releases"],
                  "size": 50},
    "dns": {"enabled": False, "upstream": "quad9", "custom_upstream": "", "pi_name": "inklang.home",
            "blocking": True, "lists": ["hagezi-multi"], "custom_lists": [], "allow": [], "hosts": [],
            "forward_local": True, "port": 53},
    "mixes": {"dw_url": "", "rr_url": "", "auto_capture": True, "device_name": "Inklang",
              "capture_time": "03:30", "auto_save": False},
    "releases": {"enabled": True, "use_liked": True, "use_followed": True, "use_history": True, "min_liked": 1,
                 "include_features": False},
    "backup": {"enabled": False, "target": "smb", "host": "", "share": "", "path": "spotify-eink",
               "wol": False, "wol_mac": "", "wol_wait": 180,
               "user": "", "password": "", "folder": "", "day": 1, "time": "03:30", "keep": 12},
    "https": {"enabled": False, "provider": "desec", "domain": "", "token": "", "point_dns": True,
              "port": 443, "redirect_port": 80},
    "web": {"enabled": True, "host": "0.0.0.0", "port": 8080, "public_url": "",
            "idle_logout_minutes": 30,     # 0 = nie automatisch abmelden
            "theme": "papier", "scheme": "auto"},   # Standard-Stil für neue Benutzer und die Anmeldeseite
    "history": {"enabled": True, "file": "history.db"},
    "eq": {"enabled": False, "gains": [0.0] * 10},    # Equalizer für den Pi-Lautsprecher (eq.py)
    "weather": {"enabled": False, "place": "", "lat": None, "lon": None},   # Wetter auf großen Panels (weather.py)
}
# Was die Webapp ändern darf: Abschnitt -> Schlüssel -> (Typ, Min, Max)
# Typen: int, float, bool, str, "time" (HH:MM), "secret" (wird nie ausgeliefert), "list", ("choice", ...)
EDITABLE = {
    "behaviour": {"refresh_seconds": (int, 30, 600), "poll_seconds": (int, 5, 120), "idle_poll_seconds": (int, 30, 600),
                  "sleep_after_minutes": (int, 1, 240), "queue_length": (int, 0, 3),
                  "show_cover": (bool, None, None), "show_qr": (bool, None, None),
                  "cover_style": (("choice", "atkinson", "floyd"), None, None)},
    "display": {"enabled": (bool, None, None), "picture": (bool, None, None), "layout": (str, None, 20),
                "picture_fit": (("choice", "fill", "fit"), None, None),
                "rotate": (int, 0, 180), "partial_refresh": (bool, None, None),
                "full_refresh_every": (int, 1, 60)},
    "night": {"enabled": (bool, None, None), "start": ("time", None, None), "end": ("time", None, None),
              "show_music": (bool, None, None)},
    "weekly": {"enabled": (bool, None, None), "weekday": (int, 0, 6), "start": ("time", None, None),
               "end": ("time", None, None)},
    "playlists": {"auto_sync": (bool, None, None), "sync_time": ("time", None, None),
                  "enabled": ("list", None, None), "size": (int, 10, 100)},
    "dns": {"enabled": (bool, None, None), "upstream": (("choice", "quad9", "cloudflare", "google", "custom"), None, None),
            "custom_upstream": (str, None, 200), "pi_name": (str, None, 63), "blocking": (bool, None, None),
            "lists": ("list", None, None), "custom_lists": ("list", None, None), "allow": ("list", None, None),
            "hosts": ("raw", None, None), "forward_local": (bool, None, None)},
    "mixes": {"dw_url": (str, None, 300), "rr_url": (str, None, 300), "auto_capture": (bool, None, None),
              "device_name": (str, None, 100), "capture_time": ("time", None, None), "auto_save": (bool, None, None)},
    "releases": {"enabled": (bool, None, None), "use_liked": (bool, None, None), "use_followed": (bool, None, None),
                 "use_history": (bool, None, None), "min_liked": (int, 1, 20), "include_features": (bool, None, None)},
    "web": {"idle_logout_minutes": (int, 0, 1440),
            "theme": (("choice", "papier", "modern"), None, None), "scheme": (("choice", "auto", "light", "dark"), None, None)},
    "eq": {"enabled": (bool, None, None), "gains": ("raw", None, None)},   # gains vorher eq.clean_gains
    "weather": {"enabled": (bool, None, None), "place": (str, None, 120), "lat": (float, -90, 90),
                "lon": (float, -180, 180)},
    "https": {"enabled": (bool, None, None), "provider": (("choice", "desec", "dynv6", "ipv64", "duckdns", "cloudflare"), None, None),
              "domain": (str, None, 253), "token": ("secret", None, 300), "point_dns": (bool, None, None)},
    "backup": {"enabled": (bool, None, None), "target": (("choice", "smb", "folder"), None, None),
               "wol": (bool, None, None), "wol_mac": (str, None, 17), "wol_wait": (int, 30, 900),
               "host": (str, None, 200), "share": (str, None, 200), "path": (str, None, 300),
               "user": (str, None, 200), "password": ("secret", None, 200), "folder": (str, None, 300),
               "day": (int, 1, 28), "time": ("time", None, None), "keep": (int, 1, 120)},
}
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


# ----------------------------------------------------------------- Konfiguration
def load_config(path: Path) -> dict:
    cfg = {k: dict(v) for k, v in DEFAULTS.items()}
    if path.exists():
        with open(path, "rb") as f:
            for section, values in tomllib.load(f).items():
                cfg.setdefault(section, {}).update(values)
    if SETTINGS_FILE.exists():  # In der Webapp geänderte Werte haben Vorrang
        try:
            for section, values in json.loads(SETTINGS_FILE.read_text()).items():
                cfg.setdefault(section, {}).update(values)
        except Exception:
            log.exception("settings.json ignoriert")
    return cfg


def editable_settings(cfg: dict, reveal: bool = False) -> dict:
    out = {}
    for s, keys in EDITABLE.items():
        out[s] = {}
        for k, (typ, _, _) in keys.items():
            v = cfg[s].get(k)
            if typ == "secret" and not reveal:
                out[s][f"has_{k}"] = bool(v)
                continue
            out[s][k] = v
    return out


def apply_settings(cfg: dict, new: dict) -> dict:
    """Validiert Werte aus der Webapp, übernimmt sie live und speichert sie in settings.json."""
    errors = []
    for section, keys in EDITABLE.items():
        for key, (typ, lo, hi) in keys.items():
            if key not in (new.get(section) or {}):
                continue
            val = new[section][key]
            if typ is bool:
                val = bool(val)
            elif typ is float:
                if val in (None, ""):
                    val = None
                else:
                    try:
                        val = max(lo, min(hi, round(float(val), 4)))
                    except (TypeError, ValueError):
                        errors.append(f"{section}.{key}: Zahl erwartet")
                        continue
            elif typ is int:
                val = max(lo, min(hi, int(val)))
                if key == "rotate":
                    val = 180 if val >= 90 else 0
            elif typ == "time":
                if not _TIME.match(str(val)):
                    errors.append(f"{section}.{key}: Uhrzeit im Format HH:MM")
                    continue
                h, m = str(val).split(":")
                val = f"{int(h):02d}:{m}"
            elif typ == "list":
                val = [str(x).strip() for x in (val or []) if str(x).strip()][:500]
            elif typ == "raw":                        # vom Aufrufer geprüft (z. B. DNS-Namen)
                val = val if isinstance(val, list) else []
            elif isinstance(typ, tuple) and typ[0] == "choice":
                if val not in typ[1:]:
                    errors.append(f"{section}.{key}: ungültig")
                    continue
            elif typ == "secret":
                if val in (None, ""):      # leer = unverändert lassen
                    continue
                val = str(val)[:hi]
            else:
                val = str(val).strip()[:hi]
            cfg[section][key] = val
    SETTINGS_FILE.write_text(json.dumps(editable_settings(cfg, reveal=True), indent=2, ensure_ascii=False))
    try:
        os.chmod(SETTINGS_FILE, 0o600)   # enthält ggf. das NAS-Passwort
    except OSError:
        pass
    result = editable_settings(cfg)
    if errors:
        result["errors"] = errors
    return result


# ------------------------------------------------------------------- Version
def version() -> str:
    v = (APP_DIR / "VERSION").read_text().strip() if (APP_DIR / "VERSION").exists() else "dev"
    try:
        import subprocess
        h = subprocess.run(["git", "-C", str(APP_DIR), "rev-parse", "--short", "HEAD"], capture_output=True,
                           text=True, timeout=3).stdout.strip()
        return f"{v} ({h})" if h else v
    except Exception:
        return v


# ------------------------------------------------------------------- Zeiten
def parse_hm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def in_window(now: datetime, start: str, end: str) -> bool:
    """Liegt now im Zeitfenster? Fenster über Mitternacht (22:00–08:00) werden unterstützt."""
    a, b, t = parse_hm(start), parse_hm(end), now.time()
    return (a <= t < b) if a <= b else (t >= a or t < b)


def is_night(cfg: dict, now: datetime | None = None) -> bool:
    n = cfg["night"]
    return bool(n["enabled"]) and in_window(now or datetime.now(), n["start"], n["end"])


def is_weekly_time(cfg: dict, now: datetime | None = None) -> bool:
    w, now = cfg["weekly"], now or datetime.now()
    return bool(w["enabled"]) and now.weekday() == int(w["weekday"]) and in_window(now, w["start"], w["end"])


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # schickt nichts, ermittelt nur die eigene Adresse
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


HTTPS_ACTIVE = threading.Event()     # HTTPS-Server läuft mit gültigem Zertifikat


def webapp_url(cfg: dict) -> str:
    if cfg["web"].get("public_url"):
        return cfg["web"]["public_url"]
    h = cfg.get("https") or {}
    if h.get("enabled") and h.get("domain") and HTTPS_ACTIVE.is_set():
        port = int(h.get("port", 443))
        return f"https://{h['domain']}" + ("" if port == 443 else f":{port}")
    port = int(cfg["web"]["port"])
    return f"http://{lan_ip()}" + ("" if port == 80 else f":{port}")


# ------------------------------------------------------------- Log-Puffer
class RingLog(logging.Handler):
    """Die letzten Log-Zeilen für die System-Seite."""

    def __init__(self, size: int = 400):
        super().__init__(logging.INFO)
        self.lines: collections.deque = collections.deque(maxlen=size)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%d.%m. %H:%M:%S"))

    def emit(self, record):
        try:
            self.lines.append((record.levelname, self.format(record)))
        except Exception:
            pass


RING = RingLog()


# ----------------------------------------------------------- Gemeinsamer Zustand
class Shared:
    """Zustand, den Display-Schleife, Webapp und Zeitplaner teilen."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.started = time.time()
        self.wake = threading.Event()   # Webapp -> Schleife: sofort neu abfragen
        self.force_redraw = False       # Webapp -> Schleife: Display neu zeichnen
        self.png = b""
        self.image_time = 0.0
        self.mode = "start"             # start | playing | sleep | night | weekly | error
        self.playback: NowPlaying | None = None
        self.playback_time = 0.0
        self.last_ok = 0.0              # letzte erfolgreiche Spotify-Abfrage
        self.queue: list[QueueItem] = []
        self.error = ""
        self.limited_until = 0.0        # Spotify-Kontingent gesperrt bis (Unix-Zeit)
        self.web_seen = 0.0             # letzter Abruf von /api/state -> schneller abfragen
        self.refreshes = {"full": 0, "partial": 0}
        self.display = None             # Display-Objekt (für Fehlermeldungen in der Webapp)
        # optionale Bausteine (None, wenn abgeschaltet)
        self.history = None
        self.tracker = None
        self.stats = None
        self.enricher = None
        self.playlists = None
        self.backup = None
        self.releases = None
        self.mixes = None
        self.dns = None
        self.scheduler = None
        self.updater = None
        self.tls = None
        self.tailscale = None           # Fernzugriff über Tailscale (tailscale.py)
        self.wlan = None                # WLAN-Qualität im Minutentakt (wlan.py)
        self.servers = None
        self.soloist = None             # lokaler Spotify-Soloist-Lautsprecher (WebSocket)
        self.eq = None                  # Equalizer für den Pi-Lautsprecher (eq.py)
        self.health = None              # Wachhund + Blackbox (health.py)
        self.viz = None                 # Live-Klangdaten für die Bühne (viz.py)
        self.weather = None             # Wetter für große Panels (weather.py)
        self.layouts = None             # Display-Layouts (layouts.py)
        self.busy = None                # Webapp-Sperrbildschirm: {"kind": "restart"|"reboot"|"poweroff", ...}
        self.sp = None

    def poke(self, redraw: bool = False) -> None:
        if redraw:
            self.force_redraw = True
        self.wake.set()


def count_refresh(shared: Shared, kind) -> None:
    if kind in shared.refreshes:
        shared.refreshes[kind] += 1


def present(shared: Shared, disp, img, force_full: bool = False, quiet: bool = False) -> None:
    kind = disp.show(img, force_full=force_full, quiet=quiet)
    count_refresh(shared, kind)
    buf = io.BytesIO()
    (img if img.mode == "RGB" else img.convert("L")).save(buf, "PNG")   # Rot auch in der Webapp zeigen
    shared.png, shared.image_time = buf.getvalue(), time.time()
