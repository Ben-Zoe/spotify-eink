"""Equalizer für den Pi-Lautsprecher (Spotify Soloist → PipeWire → Soundkarte).

Ein eigener kleiner PipeWire-Prozess (Benutzerdienst inklang-eq) stellt die virtuelle Ausgabe
„inklang_eq“ bereit: Vorverstärkung + 10 Peaking-Filter (31 Hz … 16 kHz), danach geht es zur
USB-Soundkarte. Soloist spielt in diese Ausgabe. Regler ändern die Filter live per pw-cli,
ohne Aussetzer; gespeichert werden die Werte zusätzlich in der Konfigurationsdatei des Dienstes,
damit sie auch nach einem Neustart gelten.

„Aus“ heißt: alle Bänder 0 dB – die Filter lassen das Signal dann unverändert durch.

Auf der Kommandozeile (von setup_connect.sh benutzt):
    python eq.py install     Dienst einrichten bzw. aktualisieren und Soloist neu starten
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)

BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
Q = 1.41                    # eine Oktave breit
LIMIT = 12.0                # ± dB je Band
RATE = 48000
SINK = "inklang_eq"
UNIT = "inklang-eq.service"

PRESETS = {                 # Name, Gains je Band in dB
    "flat":       ("Neutral",            [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
    "bass":       ("Mehr Bass",          [4, 4, 3, 1.5, 0.5, 0, 0, 0, 0, 0]),
    "bass_plus":  ("Viel Bass",          [7, 6.5, 5, 2.5, 0.5, 0, 0, 0, 0, 0]),
    "treble":     ("Mehr Höhen",         [0, 0, 0, 0, 0, 0.5, 1.5, 3, 4, 4]),
    "loudness":   ("Loudness",           [5, 4, 2, 0, -1, -1, 0, 1.5, 3, 4]),
    "voice":      ("Stimme & Podcast",   [-4, -3, -1.5, 0, 1.5, 3, 3.5, 2.5, 1, 0]),
    "acoustic":   ("Akustik",            [1.5, 1.5, 1, 0.5, 1, 1.5, 2, 2.5, 2, 1]),
    "electronic": ("Elektronisch",       [4.5, 4, 1.5, 0, -1.5, 0.5, 1, 2, 3, 3.5]),
    "small":      ("Kleine Lautsprecher", [-6, -3, 2, 2, 0.5, 0, 0, 1, 1.5, 0.5]),
}

HOME = Path.home()
CONF_FILE = HOME / ".config" / "inklang" / "eq-pipewire.conf"
UNIT_FILE = HOME / ".config" / "systemd" / "user" / UNIT
SOLOIST_ENV = HOME / ".config" / "inklang" / "soloist.env"
SOLOIST_UNIT = HOME / ".config" / "systemd" / "user" / "inklang-soloist.service"


# ------------------------------------------------------------------- Rechnen
def clean_gains(gains) -> list[float]:
    """Genau 10 Werte, auf 0,5 dB gerundet und auf ±LIMIT begrenzt."""
    out = []
    for i in range(len(BANDS)):
        try:
            v = float(gains[i])
        except (TypeError, ValueError, IndexError):
            v = 0.0
        if not math.isfinite(v):
            v = 0.0
        out.append(round(max(-LIMIT, min(LIMIT, v)) * 2) / 2)
    return out


def _peaking_db(f: float, f0: float, gain: float) -> float:
    """Betragsgang eines Peaking-Biquads (RBJ, wie PipeWires bq_peaking) bei f in dB."""
    if gain == 0:
        return 0.0
    A = 10 ** (gain / 40)
    w0 = 2 * math.pi * f0 / RATE
    alpha = math.sin(w0) / (2 * Q)
    cw = math.cos(w0)
    b0, b1, b2 = 1 + alpha * A, -2 * cw, 1 - alpha * A
    a0, a1, a2 = 1 + alpha / A, -2 * cw, 1 - alpha / A
    w = 2 * math.pi * f / RATE
    z1, z2 = complex(math.cos(-w), math.sin(-w)), complex(math.cos(-2 * w), math.sin(-2 * w))
    h = (b0 + b1 * z1 + b2 * z2) / (a0 + a1 * z1 + a2 * z2)
    return 20 * math.log10(max(abs(h), 1e-9))


def response_db(gains, f: float) -> float:
    return sum(_peaking_db(f, f0, g) for f0, g in zip(BANDS, gains))


def preamp_db(gains) -> float:
    """So viel leiser vorab, dass die lauteste Stelle der Kurve 0 dB nicht überschreitet."""
    if not any(gains):
        return 0.0
    peak = max(response_db(gains, 20 * (1000 ** (i / 200))) for i in range(201))   # 20 Hz … 20 kHz
    return -round(max(0.0, peak), 1)


def preset_of(gains) -> str:
    for key, (_, g) in PRESETS.items():
        if [float(x) for x in g] == list(gains):
            return key
    return "custom"


def effective(cfg_eq: dict) -> list[float]:
    return clean_gains(cfg_eq.get("gains")) if cfg_eq.get("enabled") else [0.0] * len(BANDS)


# ------------------------------------------------------------ System-Aufrufe
def _env() -> dict:
    """Der App-Dienst läuft als Systemdienst – für PipeWire und systemctl --user braucht es die Sitzung."""
    env = dict(os.environ)
    run = f"/run/user/{os.getuid()}"
    env.setdefault("XDG_RUNTIME_DIR", run)
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={env['XDG_RUNTIME_DIR']}/bus")
    return env


def _run(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


def _sinks() -> list[str]:
    r = _run(["pactl", "list", "short", "sinks"], 5)
    return [ln.split("\t")[1] for ln in r.stdout.splitlines() if ln.count("\t") >= 1] if r.returncode == 0 else []


def _soloist_sink() -> str:
    """Soundkarte hinter dem EQ: INKLANG_SINK aus soloist.env, sonst die erste USB-Soundkarte."""
    try:
        m = re.search(r"^INKLANG_SINK=(.*)$", SOLOIST_ENV.read_text(), re.M)
        if m and m.group(1).strip():
            return m.group(1).strip()
    except OSError:
        pass
    return next((s for s in _sinks() if "usb" in s.lower() and s != SINK), "")


def _q(s: str) -> str:
    return json.dumps(s)          # SPA-JSON versteht normale JSON-Strings


def pipewire_conf(gains, target: str) -> str:
    gains = clean_gains(gains)
    pre = 10 ** (preamp_db(gains) / 20)
    nodes = [f'        {{ type = builtin name = pre label = mixer control = {{ "Gain 1" = {pre:.6f} }} }}']
    for i, (f0, g) in enumerate(zip(BANDS, gains), 1):
        nodes.append(f'        {{ type = builtin name = b{i} label = bq_peaking '
                     f'control = {{ "Freq" = {float(f0):.1f} "Q" = {Q} "Gain" = {g:.1f} }} }}')
    links = ['        { output = "pre:Out" input = "b1:In" }']
    links += [f'        {{ output = "b{i}:Out" input = "b{i + 1}:In" }}' for i in range(1, len(BANDS))]
    target_line = f"\n            target.object = {_q(target)}" if target else ""
    return f"""# Von Inklang geschrieben (Equalizer). Änderungen in der Webapp unter System → Equalizer.
context.properties = {{
    log.level = 0
}}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
  {{ name = libpipewire-module-rt args = {{ nice.level = -11 }} flags = [ ifexists nofail ] }}
  {{ name = libpipewire-module-protocol-native }}
  {{ name = libpipewire-module-client-node }}
  {{ name = libpipewire-module-adapter }}
  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "Inklang Equalizer"
      media.name       = "Inklang Equalizer"
      filter.graph = {{
        nodes = [
{chr(10).join(nodes)}
        ]
        links = [
{chr(10).join(links)}
        ]
        inputs  = [ "pre:In 1" ]
        outputs = [ "b{len(BANDS)}:Out" ]
      }}
      audio.channels = 2
      audio.position = [ FL FR ]
      capture.props = {{
        node.name      = "{SINK}"
        media.class    = Audio/Sink
        priority.session = 100
      }}
      playback.props = {{
        node.name      = "{SINK}.out"
        node.passive   = true{target_line}
      }}
    }}
  }}
]
"""


def unit_text() -> str:
    return f"""[Unit]
Description=Inklang Equalizer (PipeWire-Filter)
After=pipewire.service wireplumber.service
Requires=pipewire.service
PartOf=pipewire.service

[Service]
ExecStart={shutil.which("pipewire") or "/usr/bin/pipewire"} -c {CONF_FILE}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=pipewire.service
"""


# ----------------------------------------------------------------- Equalizer
class Equalizer:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.Lock()
        self._node: int | None = None

    # Zustand
    def available(self) -> bool:
        return bool(shutil.which("pw-cli") and shutil.which("pw-dump") and shutil.which("pipewire"))

    def installed(self) -> bool:
        return UNIT_FILE.exists() and CONF_FILE.exists()

    def running(self) -> bool:
        return self._find_node(refresh=True) is not None

    def status(self, running: bool | None = None) -> dict:
        c = self.cfg.setdefault("eq", {})
        gains = clean_gains(c.get("gains"))
        avail = self.available()
        inst = avail and self.installed()
        return {
            "available": avail,
            "installed": inst,
            "running": inst and (self.running() if running is None else running),
            "enabled": bool(c.get("enabled")),
            "gains": gains,
            "preset": preset_of(gains),
            "preamp": preamp_db(effective(c)),
            "bands": BANDS, "q": Q, "limit": LIMIT, "rate": RATE,
            "presets": [{"key": k, "name": n, "gains": [float(x) for x in g]} for k, (n, g) in PRESETS.items()],
            "soloist": SOLOIST_UNIT.exists(),
        }

    # Live ändern
    def _find_node(self, refresh: bool = False) -> int | None:
        if self._node is not None and not refresh:
            return self._node
        r = _run(["pw-dump"], 10)                     # ohne Filter-Argument: geht auch mit PipeWire 0.3.x
        self._node = None
        if r.returncode == 0:
            try:
                for o in json.loads(r.stdout or "[]"):
                    props = ((o.get("info") or {}).get("props") or {})
                    if props.get("node.name") == SINK:
                        self._node = o["id"]
                        break
            except (ValueError, KeyError, TypeError):
                log.warning("pw-dump nicht lesbar")
        return self._node

    def _set_live(self, gains) -> bool:
        pre = 10 ** (preamp_db(gains) / 20)
        params = [f'"pre:Gain 1" {pre:.6f}'] + [f'"b{i}:Gain" {g:.1f}' for i, g in enumerate(gains, 1)]
        arg = "{ params = [ " + " ".join(params) + " ] }"
        for attempt in (0, 1):                 # Knoten-ID ändert sich nach einem Neustart von PipeWire
            node = self._find_node(refresh=attempt == 1)
            if node is None:
                continue
            r = _run(["pw-cli", "set-param", str(node), "Props", arg], 8)
            if r.returncode == 0 and "error" not in (r.stdout + r.stderr).lower():
                return True
        return False

    def _write_conf(self, gains, target: str | None = None) -> None:
        if target is None:                     # bisheriges Ziel behalten
            try:
                m = re.search(r'target\.object\s*=\s*("(?:[^"\\]|\\.)*")', CONF_FILE.read_text())
                target = json.loads(m.group(1)) if m else ""
            except (OSError, ValueError):
                target = ""
        CONF_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONF_FILE.with_suffix(".tmp")
        tmp.write_text(pipewire_conf(gains, target))
        tmp.replace(CONF_FILE)

    def apply(self) -> dict:
        """Aktuelle Einstellung live setzen und für den nächsten Start speichern."""
        gains = effective(self.cfg.get("eq", {}))
        with self.lock:
            if not (self.available() and self.installed()):
                return {"ok": False, "live": False}
            self._write_conf(gains)
            live = self._set_live(gains)
        if not live:
            log.warning("Equalizer: Werte gespeichert, aber PipeWire-Filter nicht erreichbar")
        return {"ok": True, "live": live}

    # Einrichten
    def install(self) -> dict:
        if not self.available():
            return {"ok": False, "message": "PipeWire fehlt. Bitte zuerst ./setup_connect.sh ausführen."}
        with self.lock:
            target = _soloist_sink()
            self._write_conf(effective(self.cfg.get("eq", {})), target)
            UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
            UNIT_FILE.write_text(unit_text())
            steps = [["systemctl", "--user", "daemon-reload"],
                     ["systemctl", "--user", "enable", UNIT],
                     ["systemctl", "--user", "restart", UNIT]]
            for cmd in steps:
                r = _run(cmd, 20)
                if r.returncode != 0:
                    msg = (r.stderr or r.stdout).strip()[:300]
                    log.warning("Equalizer einrichten: %s: %s", " ".join(cmd), msg)
                    return {"ok": False, "message": f"Einrichten fehlgeschlagen: {msg or 'unbekannter Fehler'}"}
            self._node = None
        found = False
        for _ in range(10):                    # bis die Ausgabe da ist
            if self._find_node(refresh=True) is not None:
                found = True
                break
            threading.Event().wait(0.5)
        if found:                              # neue Ausgaben startet WirePlumber teils sehr leise
            _run(["pactl", "set-sink-volume", SINK, "100%"], 5)
        if SOLOIST_UNIT.exists():              # Soloist auf die EQ-Ausgabe umlenken
            _run(["systemctl", "--user", "try-restart", "inklang-soloist.service"], 30)
        log.info("Equalizer eingerichtet (Ziel: %s)", target or "Standardausgabe")
        return {"ok": found, "target": target,
                "message": ("Equalizer eingerichtet." + ("" if target else " Keine USB-Soundkarte gefunden, er nutzt die Standardausgabe."))
                if found else "Dienst gestartet, aber die EQ-Ausgabe erscheint nicht. Protokoll: journalctl --user -u inklang-eq"}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if sys.argv[1:] != ["install"]:
        print(__doc__)
        sys.exit(2)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import core
    cfg = core.load_config(core.APP_DIR / "config.toml")
    res = Equalizer(cfg).install()
    print(res["message"])
    sys.exit(0 if res["ok"] else 1)
