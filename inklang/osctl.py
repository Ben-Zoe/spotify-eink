#!/usr/bin/env python3
"""Hilfsprogramm für System-Updates (läuft per sudo als root, wird von install.sh nach
/usr/local/lib/spotify-eink/osctl.py kopiert). Feste Befehle, keine Argumente von außen –
die Webapp kann damit nur Pakete prüfen und das System aktualisieren.

  osctl.py check     apt-get update, dann ausstehende Pakete als JSON (auch nach /var/lib/inklang/os-check.json)
  osctl.py upgrade   startet das Update als eigene systemd-Einheit (überlebt einen Neustart von Inklang):
                     dpkg --configure -a, apt-get update, full-upgrade, autoremove, danach Neustart.
                     Fortschritt: /var/lib/inklang/os-upgrade.json und .log (für alle lesbar)

Konfigurationsdateien, die man selbst geändert hat, bleiben erhalten (--force-confold).
Schlägt ein Schritt fehl, wird nicht neu gestartet.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

STATE_DIR = Path("/var/lib/inklang")
CHECK = STATE_DIR / "os-check.json"
STATE = STATE_DIR / "os-upgrade.json"
LOG = STATE_DIR / "os-upgrade.log"
UNIT = "inklang-os-upgrade"
ENV = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "a", "LC_ALL": "C.UTF-8",
       "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
APT = ["apt-get", "-y", "-q", "-o", "DPkg::Lock::Timeout=600",
       "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"]
INST = re.compile(r"^Inst (\S+)(?: \[([^\]]+)\])? \((\S+)")


def out(ok: bool, **kw) -> None:
    print(json.dumps({"ok": ok, **kw}, ensure_ascii=False))
    sys.exit(0 if ok else 1)


def _write(path: Path, data: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    os.chmod(tmp, 0o644)
    tmp.replace(path)


def pending() -> list[dict]:
    """Was ein full-upgrade installieren würde (Simulation, ändert nichts)."""
    r = subprocess.run(["apt-get", "-s", "-q", "full-upgrade"], capture_output=True, text=True, env=ENV, timeout=300)
    pk = []
    for line in r.stdout.splitlines():
        m = INST.match(line)
        if m:
            pk.append({"name": m.group(1), "old": m.group(2) or "", "new": m.group(3)})
    return pk


def check() -> None:
    r = subprocess.run(["apt-get", "-q", "update"], capture_output=True, text=True, env=ENV, timeout=600)
    if r.returncode:
        msg = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["apt-get update fehlgeschlagen"]
        out(False, error=msg[0])
    pk = pending()
    data = {"time": time.time(), "count": len(pk), "packages": pk}
    _write(CHECK, data)
    out(True, **data)


def upgrade() -> None:
    st = _read(STATE)
    if st.get("state") == "running" and time.time() - st.get("since", 0) < 3 * 3600:
        out(False, error="Ein System-Update läuft bereits.")
    subprocess.run(["systemctl", "reset-failed", UNIT], capture_output=True)
    r = subprocess.run(["systemd-run", f"--unit={UNIT}", "--collect", "--quiet",
                        "--property=KillMode=process",  # apt nicht mitten im Schreiben abbrechen
                        sys.executable, str(Path(__file__).resolve()), "_run"],
                       capture_output=True, text=True)
    if r.returncode:
        out(False, error=(r.stderr or "systemd-run fehlgeschlagen").strip())
    out(True, started=True)


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _run() -> None:
    """Das eigentliche Update (in der systemd-Einheit, nicht direkt aufrufen)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOG.write_text("")
    os.chmod(LOG, 0o644)
    state = {"state": "running", "since": time.time(), "step": "", "count": len(_read(CHECK).get("packages") or [])}

    def step(name: str, cmd: list[str]) -> bool:
        state["step"] = name
        _write(STATE, state)
        with LOG.open("a") as f:
            f.write(f"\n==> {name}\n")
            f.flush()
            rc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=ENV).returncode
            if rc:
                f.write(f"\n!! {name} fehlgeschlagen (Code {rc})\n")
        return rc == 0

    ok = (step("Unterbrochene Installationen abschließen", ["dpkg", "--configure", "-a"])
          and step("Paketlisten holen", APT[:1] + ["-q", "update"])
          and step("Pakete aktualisieren", APT + ["full-upgrade"])
          and step("Nicht mehr benötigte Pakete entfernen", APT + ["autoremove", "--purge"]))
    state.update(finished=time.time())
    if not ok:
        state.update(state="failed")
        _write(STATE, state)
        return
    _write(CHECK, {"time": time.time(), "count": 0, "packages": []})
    state.update(state="reboot", step="Neustart")
    _write(STATE, state)
    with LOG.open("a") as f:
        f.write("\n==> Fertig – Neustart in 5 Sekunden\n")
    time.sleep(5)
    subprocess.run(["systemctl", "reboot"])


def main() -> None:
    if os.geteuid() != 0:
        out(False, error="braucht root")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "check":
        check()
    elif cmd == "upgrade":
        upgrade()
    elif cmd == "_run":
        _run()
    else:
        out(False, error="Befehl: check | upgrade")


if __name__ == "__main__":
    main()
