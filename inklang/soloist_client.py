"""Verbindung zum lokalen Spotify-Soloist-Lautsprecher (WebSocket, nur 127.0.0.1).

Läuft Musik über den Pi, weiß Soloist sofort, was spielt – ohne die Spotify-Web-API zu fragen.
Inklang liest den Wiedergabestatus dann von hier: das spart Anfragen am Tageskontingent und
Songwechsel erscheinen ohne Verzögerung. Läuft die Musik woanders, fragt Inklang wie bisher Spotify.

Dokumentation: https://developer.spotify.com/documentation/soloist/reference/websocket-api
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from .model import NowPlaying, QueueItem

log = logging.getLogger(__name__)

DATA_DIR = Path.home() / ".local" / "share" / "soloist"
DEFAULT_PORT = 47123


def _name(entity: dict | None) -> str:
    return (((entity or {}).get("decorations") or {}).get("identity") or {}).get("name") or ""


def _id(uri: str) -> str:
    return uri.rsplit(":", 1)[-1] if uri else ""


def _cover(entity: dict | None) -> str | None:
    covers = (((entity or {}).get("decorations") or {}).get("visual_identity") or {}).get("cover") or []
    by_size = {c.get("size"): c.get("url") for c in covers if c.get("url")}
    for size in ("default", "small", "large", "xlarge"):        # ~300 px reicht fürs Display (110 px)
        if by_size.get(size):
            return by_size[size]
    return next(iter(by_size.values()), None)


def _creators(entity: dict | None) -> list[tuple[str, str]]:
    out = []
    for c in ((entity or {}).get("decorations") or {}).get("creators") or []:
        ent = c.get("entity", c) if isinstance(c, dict) else {}
        n = _name(ent)
        if n:
            out.append((_id(ent.get("uri", "")), n))
    return out


def _repeat(opts: dict) -> str:
    """Wiederhol-Modus aus den Soloist-Optionen (verschiedene Schreibweisen abdecken)."""
    r = opts.get("repeat")
    if isinstance(r, str) and r in ("off", "context", "track"):
        return r
    if opts.get("repeat_track") or opts.get("repeating_track"):
        return "track"
    if opts.get("repeat_context") or opts.get("repeating_context") or r is True:
        return "context"
    return "off"


def _parent(entity: dict | None) -> dict:
    return ((((entity or {}).get("decorations") or {}).get("parent") or {}).get("entity")) or {}


# Soloist verliert manchmal mitten in der Wiedergabe die Spotify-Sitzung (meldet sich ab und gleich
# wieder an, ist danach aber nicht mehr das aktive Gerät – die Spotify-App am PC/Handy verliert die
# Verbindung). Passiert das, holt Inklang die Wiedergabe einmal von selbst zurück.
RECOVER_WINDOW = 60     # Neuanmeldung höchstens so viele Sekunden nach dem Abmelden
RECOVER_DELAY = 4       # so lange warten, ob Soloist von selbst wieder aktiv wird
RECOVER_GAP = 120       # höchstens ein Rückholversuch pro 2 Minuten (keine Schleifen)


class Soloist(threading.Thread):
    def __init__(self, port: int | None = None, on_change=None, data_dir: Path = DATA_DIR, on_recover=None):
        super().__init__(name="soloist", daemon=True)
        self.port, self.data_dir = port, data_dir
        self.on_change = on_change or (lambda: None)
        self.on_recover = on_recover          # f(device_name): Wiedergabe per Web API auf Soloist zurückholen
        self._drop_at = 0.0                   # wann die Sitzung während der Wiedergabe verloren ging
        self._last_recover = 0.0
        self.recoveries = 0
        self.lock = threading.Lock()
        self.connected = False
        self.auth: dict = {}
        self.state: dict = {}
        self.upcoming: list[dict] = []
        self.last_msg = 0.0
        self.error = ""
        self._ws = None

    # ------------------------------------------------------------ Verbindung
    def url(self) -> str:
        port = self.port
        try:
            port = int((self.data_dir / "ws.port").read_text().strip())
        except (OSError, ValueError):
            pass
        return f"ws://127.0.0.1:{port or DEFAULT_PORT}"

    def run(self) -> None:
        try:
            import websocket          # Paket websocket-client
        except ImportError:
            self.error = "Python-Paket websocket-client fehlt"
            log.info("Soloist-Anbindung aus: %s", self.error)
            return
        quiet = False
        while True:
            try:
                ws = websocket.create_connection(self.url(), timeout=5)
                self._ws = ws
                ws.settimeout(45)
                with self.lock:
                    self.connected, self.error = True, ""
                log.info("Soloist verbunden (%s)", self.url())
                quiet = False
                self._send({"type": "command", "command": "get_auth_state"})
                while True:
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        self._send({"type": "command", "command": "get_auth_state"})   # Lebenszeichen
                        continue
                    if not raw:
                        break
                    self._on_message(json.loads(raw))
            except Exception as e:
                if not quiet:
                    log.info("Soloist nicht erreichbar (%s) – Inklang fragt Spotify direkt", type(e).__name__)
                    quiet = True
                self.error = str(e) or type(e).__name__
            finally:
                was = self.connected
                with self.lock:
                    self.connected, self.auth, self.state = False, {}, {}
                self._ws = None
                if was:
                    self.on_change()
            time.sleep(15)

    def _send(self, msg: dict) -> None:
        ws = self._ws
        if ws is not None:
            ws.send(json.dumps(msg))

    # ------------------------------------------------------------ Nachrichten
    def _on_message(self, m: dict) -> None:
        t = m.get("type")
        self.last_msg = time.time()
        changed = False
        with self.lock:
            if t == "auth_state":
                changed = (m.get("is_active"), m.get("logged_in")) != (self.auth.get("is_active"), self.auth.get("logged_in"))
                was_in, now_in = bool(self.auth.get("logged_in")), bool(m.get("logged_in"))
                if was_in and not now_in:
                    log.warning("Soloist hat die Spotify-Sitzung verloren (abgemeldet)")
                    if self.auth.get("is_active") or self.state.get("is_active") or self.state.get("status") == "playing":
                        self._drop_at = time.time()
                    self.state["is_active"] = False
                elif not was_in and now_in and self._drop_at and time.time() - self._drop_at < RECOVER_WINDOW:
                    self._drop_at = 0.0
                    threading.Thread(target=self._recover, name="soloist-recover", daemon=True).start()
                elif self.auth.get("is_active") and now_in and not m.get("is_active"):
                    log.info("Inklang ist nicht mehr das aktive Spotify-Gerät")
                self.auth = m
            elif t == "playback_state":
                self.state, changed = m, True
            elif t == "track_changed":
                self.state["item"], changed = m.get("item") or {}, True
            elif t == "playback_changed":
                self.state["status"], changed = m.get("status"), True
            elif t == "position_sync":
                self.state["position"] = m.get("position") or {}
            elif t == "volume_changed":
                self.state["volume"] = m.get("volume")
            elif t == "device_changed":
                self.auth = {**self.auth, "is_active": m.get("is_active"), "device_name": m.get("device_name")}
                self.state["is_active"], changed = m.get("is_active"), True
            elif t == "context_changed":
                self.state["context"] = m.get("context") or {}
            elif t == "options_changed":
                self.state["options"] = m.get("options") or {}
            elif t == "queue_changed":
                self.upcoming = m.get("upcoming") or []
            elif t == "error":
                log.debug("Soloist meldet: %s", m.get("message"))
        if t == "auth_state" and m.get("logged_in") and changed:
            self._send({"type": "command", "command": "get_state"})
            self._send({"type": "command", "command": "get_queue", "limit": 5})
        if changed:
            self.on_change()          # Display-Schleife sofort aufwecken

    def _recover(self) -> None:
        """Nach Abmelden + Neuanmeldung: ist Soloist nicht wieder aktiv, Wiedergabe zurückholen."""
        time.sleep(RECOVER_DELAY)
        with self.lock:
            active = bool(self.auth.get("is_active"))
            name = self.auth.get("device_name") or ""
        if active:
            log.info("Soloist ist nach der Neuanmeldung von selbst wieder aktiv")
            return
        if time.time() - self._last_recover < RECOVER_GAP:
            log.warning("Spotify-Apps müssen Inklang neu als Lautsprecher wählen")
            return
        self._last_recover = time.time()
        # 1. Soloist selbst bitten, wieder aktives Gerät zu werden und weiterzuspielen (ohne Web API)
        try:
            self._send({"type": "command", "command": "activate"})
            time.sleep(3)
            with self.lock:
                active, status = bool(self.auth.get("is_active")), self.state.get("status")
            if active:
                if status != "playing":
                    self._send({"type": "command", "command": "play"})
                self.recoveries += 1
                log.info("Soloist ist wieder das aktive Gerät, Wiedergabe läuft weiter")
                return
        except Exception as e:      # noqa: BLE001
            log.debug("activate fehlgeschlagen: %s", e)
        # 2. sonst über die Spotify Web API auf den Lautsprecher übertragen
        if not self.on_recover:
            log.warning("Spotify-Apps müssen Inklang neu als Lautsprecher wählen")
            return
        try:
            if self.on_recover(name):
                self.recoveries += 1
                log.info("Wiedergabe nach der Neuanmeldung von Soloist auf „%s“ zurückgeholt", name or "Inklang")
        except Exception as e:      # noqa: BLE001 – nie den Soloist-Thread stören
            log.warning("Wiedergabe zurückholen fehlgeschlagen: %s", e)

    # ------------------------------------------------------------ Für Inklang
    def active(self) -> bool:
        """Läuft gerade Musik über diesen Pi (Soloist ist das aktive Spotify-Gerät)?"""
        with self.lock:
            return bool(self.connected and self.auth.get("logged_in") and self.auth.get("is_active")
                        and (self.state.get("item") or {}).get("uri"))

    def now_playing(self) -> NowPlaying | None:
        if not self.active():
            return None
        with self.lock:
            s, device = dict(self.state), self.auth.get("device_name") or "Inklang"
        item = s.get("item") or {}
        etype = item.get("entity_type") or ""
        uri = item.get("uri", "")
        status = s.get("status") or "idle"
        pos = s.get("position") or {}
        progress = int(pos.get("position_ms") or 0)
        if pos.get("timestamp_ms") and pos.get("speed"):
            progress += int((time.time() * 1000 - pos["timestamp_ms"]) * float(pos["speed"]))
        duration = int(((item.get("decorations") or {}).get("playback") or {}).get("duration_ms") or 0)
        if duration:
            progress = max(0, min(progress, duration))
        opts = s.get("options") or {}
        common = dict(progress_ms=progress, is_playing=status in ("playing", "buffering"), device=device,
                      device_id="", volume=s.get("volume"), shuffle=bool(opts.get("shuffle")), repeat=_repeat(opts),
                      context_uri=(s.get("context") or {}).get("uri") or "")
        if etype == "ad":
            return NowPlaying("ad", "ad", "Werbung", "Gleich geht's weiter", "", duration_ms=0, **common)
        parent = _parent(item)
        if etype == "episode":
            return NowPlaying(kind="episode", item_id=_id(uri), title=_name(item), subtitle=_name(parent), album="",
                              duration_ms=duration, cover_url=_cover(item) or _cover(parent), uri=uri, **common)
        artists = _creators(item)
        return NowPlaying(kind="track", item_id=_id(uri), title=_name(item),
                          subtitle=", ".join(n for _, n in artists), album=_name(parent), duration_ms=duration,
                          cover_url=_cover(parent) or _cover(item), uri=uri, artists=artists, **common)

    def queue(self, n: int = 3) -> list[QueueItem]:
        with self.lock:
            entries = list(self.upcoming[:n])
        out = []
        for e in entries:
            it = e.get("item") or {}
            ep = it.get("entity_type") == "episode"
            sub = _name(_parent(it)) if ep else ", ".join(x for _, x in _creators(it))
            out.append(QueueItem(_name(it), sub, "episode" if ep else "track"))
        return out

    def wake(self) -> bool:
        """Soloist bitten, sich bei Spotify als Gerät zu melden (taucht dann in der Geräteliste auf)."""
        with self.lock:
            ok = self.connected and bool(self.auth.get("logged_in"))
        if not ok:
            return False
        try:
            self._send({"type": "command", "command": "activate"})
            return True
        except Exception as e:      # noqa: BLE001
            log.debug("activate fehlgeschlagen: %s", e)
            return False

    def status(self) -> dict:
        with self.lock:
            return dict(connected=self.connected, logged_in=bool(self.auth.get("logged_in")),
                        active=bool(self.auth.get("is_active")), device_name=self.auth.get("device_name") or "",
                        status=self.state.get("status") or "", error=self.error if not self.connected else "")
