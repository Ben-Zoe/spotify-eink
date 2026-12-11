"""System-Updates (apt) aus der Webapp – Lesen des Zustands und Aufruf des root-Helfers osctl.py.

Der Helfer läuft per sudo (Regel aus install.sh) und schreibt seinen Fortschritt nach
/var/lib/inklang/os-upgrade.json und .log; die Webapp liest nur diese Dateien.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

HELPER = Path("/usr/local/lib/spotify-eink/osctl.py")
STATE_DIR = Path("/var/lib/inklang")
CHECK = STATE_DIR / "os-check.json"
STATE = STATE_DIR / "os-upgrade.json"
LOG = STATE_DIR / "os-upgrade.log"
STALE = 3 * 3600            # „läuft“ älter als das: hängengeblieben (z. B. Strom weg)


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def boot_time() -> float:
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except OSError:
        pass
    return 0.0


def log_tail(n: int = 40) -> list[str]:
    try:
        lines = LOG.read_text(errors="replace").splitlines()
    except OSError:
        return []
    return [ln[:240] for ln in lines if ln.strip()][-n:]


def steps() -> list[str]:
    """Die Schritte aus dem Protokoll (Zeilen „==> …“) für den Sperrbildschirm."""
    try:
        return [ln[4:] for ln in LOG.read_text(errors="replace").splitlines() if ln.startswith("==> ")]
    except OSError:
        return []


def run_state() -> dict:
    st = _read(STATE)
    s = st.get("state")
    if s == "running" and time.time() - st.get("since", 0) > STALE:
        st["state"] = "stale"
    if s == "reboot" and boot_time() > st.get("finished", 0):
        st["state"] = "done"                       # Neustart ist passiert
    return st


def busy() -> dict | None:
    st = run_state()
    if st.get("state") in ("running", "reboot"):
        return {"kind": "osupgrade", "since": st.get("since"), "log": steps()}
    return None


def error() -> str:
    st = run_state()
    if st.get("state") == "failed" and time.time() - st.get("finished", 0) < 600:
        return f"System-Update fehlgeschlagen beim Schritt „{st.get('step', '?')}“. Details unter System → Software."
    return ""


def status() -> dict:
    return {"installed": HELPER.exists(), "check": _read(CHECK) or None, "run": run_state() or None,
            "log": log_tail() if STATE.exists() else []}


def call(cmd: str, timeout: float) -> dict:
    """osctl.py check | upgrade per sudo. Wirft RuntimeError mit lesbarer Meldung."""
    if not HELPER.exists():
        raise RuntimeError("System-Updates sind noch nicht eingerichtet. Einmal per SSH ./update.sh ausführen.")
    try:
        r = subprocess.run(["sudo", "-n", "/usr/bin/python3", str(HELPER), cmd], capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Dauert zu lange – später noch einmal versuchen.")
    if r.returncode and re.search(r"password is required|a password|sudo:", r.stderr or ""):
        raise RuntimeError("Dafür fehlen Rechte (sudo ohne Passwort). Einmal ./update.sh ausführen.")
    try:
        data = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError((r.stderr or r.stdout or "Unbekannter Fehler").strip()[-300:])
    if not data.get("ok"):
        raise RuntimeError(data.get("error") or "Fehlgeschlagen")
    return data
