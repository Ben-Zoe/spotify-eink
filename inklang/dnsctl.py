#!/usr/bin/env python3
"""Hilfsprogramm für den DNS-Server (läuft per sudo als root, wird von install.sh nach
/usr/local/lib/spotify-eink/dnsctl.py kopiert). Es ist der einzige Teil mit Root-Rechten
und übernimmt nur Konfigurationszeilen, die einer festen Positivliste entsprechen.

  dnsctl.py apply <ordner>   Konfiguration aus <ordner> prüfen, übernehmen, dnsmasq neu starten
  dnsctl.py enable|disable   DNS-Server einschalten (auch beim Booten) bzw. ausschalten
  dnsctl.py drain-log        Abfrage-Protokoll ausgeben und leeren (für die Statistik)
  dnsctl.py status           Zustand als JSON
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = os.environ.get("DNSCTL_ROOT", "")              # nur für Tests: alles unter einem Testordner
NO_SYSTEMD = bool(os.environ.get("DNSCTL_NOSYSTEMD"))  # nur für Tests: dnsmasq direkt starten
CONF_DIR = Path(ROOT + "/etc/dnsmasq.d")
MAIN = CONF_DIR / "spotify-eink.conf"
BLOCK = CONF_DIR / "spotify-eink-block.conf"
LOG_DIR = Path(ROOT + "/run/spotify-eink-dns")
LOG = LOG_DIR / "query.log"
TMPFILES = Path(ROOT + "/etc/tmpfiles.d/spotify-eink-dns.conf")
PIDFILE = LOG_DIR / "dnsmasq.pid"

IP4 = r"\d{1,3}(?:\.\d{1,3}){3}"
IP6 = r"[0-9a-fA-F:]{2,39}"
DOM = r"[a-z0-9_](?:[a-z0-9_.-]{0,251}[a-z0-9_])?"
MAIN_OK = re.compile(
    r"^(?:#.*"
    r"|port=\d{1,5}|domain-needed|bogus-priv|no-resolv|local-service|bind-dynamic|bind-interfaces|dns-loop-detect"
    r"|stop-dns-rebind|rebind-localhost-ok"
    rf"|listen-address={IP4}"
    rf"|server={IP4}(?:#\d{{1,5}})?|server={IP6}"
    rf"|server=/{DOM}/(?:{IP4}|#)"
    rf"|rev-server={IP4}/\d{{1,2}},{IP4}"
    r"|cache-size=\d{1,6}"
    rf"|interface-name={DOM},[a-z0-9]{{1,15}}"
    rf"|host-record={DOM},(?:{IP4}|{IP6})"
    r"|log-queries|log-facility=" + re.escape(str(LOG)) +
    r")$")
BLOCK_OK = re.compile(rf"^(?:#.*|local=/{DOM}/)$")


def fail(msg: str, code: int = 1):
    print(json.dumps({"ok": False, "error": msg}))
    sys.exit(code)


def read_plain(path: Path) -> str:
    """Nur echte Dateien lesen – keine Verknüpfungen (sonst könnte man fremde Dateien unterschieben)."""
    if path.is_symlink() or path.parent.is_symlink():
        fail(f"{path.name}: Verknüpfungen sind nicht erlaubt")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding="utf-8", errors="replace") as f:
        return f.read()


def check(path: Path, rx: re.Pattern, max_lines: int) -> list[str]:
    lines = read_plain(path).splitlines()
    if len(lines) > max_lines:
        fail(f"{path.name}: zu viele Zeilen ({len(lines)})")
    for n, ln in enumerate(lines, 1):
        if ln.strip() and not rx.match(ln.strip()):
            fail(f"{path.name}, Zeile {n} ist nicht erlaubt")   # Inhalt bewusst nicht ausgeben
    return lines


def ensure_logdir() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        shutil.chown(LOG_DIR, user="dnsmasq")
    except (LookupError, PermissionError, OSError):
        pass
    if not ROOT:   # /run ist nach jedem Neustart leer: Ordner beim Booten anlegen lassen
        TMPFILES.parent.mkdir(parents=True, exist_ok=True)
        TMPFILES.write_text("d /run/spotify-eink-dns 0755 dnsmasq root -\n")


def service(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", *args, "dnsmasq"], capture_output=True, text=True, timeout=30)


def running() -> bool:
    if NO_SYSTEMD:
        try:
            os.kill(int(PIDFILE.read_text()), 0)
            return True
        except (OSError, ValueError):
            return False
    return service("is-active").stdout.strip() == "active"


def enabled() -> bool:
    if NO_SYSTEMD:
        return MAIN.exists()
    return service("is-enabled").stdout.strip() == "enabled"


def restart() -> None:
    ensure_logdir()
    if NO_SYSTEMD:
        stop()
        files = [MAIN] + ([BLOCK] if BLOCK.exists() else [])
        cmd = ["dnsmasq", f"--pid-file={PIDFILE}", "--user=root", "--conf-file=/dev/null"] + [f"--conf-file={f}" for f in files]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            fail("dnsmasq startet nicht: " + (r.stderr or r.stdout).strip()[:300])
        return
    r = service("restart")
    if r.returncode:
        fail("dnsmasq startet nicht: " + (r.stderr or r.stdout).strip()[:300])


def stop() -> None:
    if NO_SYSTEMD:
        try:
            os.kill(int(PIDFILE.read_text()), signal.SIGTERM)
            time.sleep(0.3)
        except (OSError, ValueError):
            pass
        return
    service("stop")


def syntax_ok() -> tuple[bool, str]:
    if NO_SYSTEMD:
        files = [MAIN] + ([BLOCK] if BLOCK.exists() else [])
        r = subprocess.run(["dnsmasq", "--test", "--conf-file=/dev/null"] + [f"--conf-file={f}" for f in files],
                           capture_output=True, text=True)
    else:
        r = subprocess.run(["dnsmasq", "--test"], capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or r.stdout).strip()


def apply(staging: Path) -> None:
    new_main, new_block = staging / "spotify-eink.conf", staging / "block.conf"
    if not new_main.is_file():
        fail("Konfiguration fehlt")
    main_lines = check(new_main, MAIN_OK, 5000)
    has_block = new_block.is_file() or new_block.is_symlink()
    block_lines = check(new_block, BLOCK_OK, 1_500_000) if has_block else []
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    backups = {}
    for f in (MAIN, BLOCK):
        if f.exists():
            backups[f] = f.with_suffix(".bak")
            shutil.copy2(f, backups[f])
    MAIN.write_text("\n".join(main_lines) + "\n")       # geprüfter Inhalt, keine Dateikopie
    if has_block:
        BLOCK.write_text("\n".join(block_lines) + "\n")
    elif BLOCK.exists():
        BLOCK.unlink()
    for f in (MAIN, BLOCK):
        if f.exists():
            os.chmod(f, 0o644)
    ok, out = syntax_ok()
    if not ok:                         # alte Konfiguration zurück, DNS läuft weiter wie vorher
        for f, b in backups.items():
            shutil.copy2(b, f)
        if BLOCK not in backups and BLOCK.exists():
            BLOCK.unlink()
        fail("dnsmasq lehnt die Konfiguration ab: " + out[:300])
    if running() or enabled():
        restart()
    print(json.dumps({"ok": True, "running": running()}))


def main() -> None:
    if len(sys.argv) < 2:
        fail("Befehl fehlt")
    cmd = sys.argv[1]
    if cmd == "apply" and len(sys.argv) == 3:
        apply(Path(sys.argv[2]))
    elif cmd == "enable":
        if not MAIN.exists():
            fail("Noch keine Konfiguration übernommen")
        ensure_logdir()
        if not NO_SYSTEMD:
            r = service("enable")
            if r.returncode:
                fail(r.stderr.strip()[:300])
        restart()
        print(json.dumps({"ok": True, "running": running()}))
    elif cmd == "disable":
        if not NO_SYSTEMD:
            service("disable")
        stop()
        print(json.dumps({"ok": True, "running": running()}))
    elif cmd == "drain-log":
        if LOG.exists():
            with open(LOG, "r+", encoding="utf-8", errors="replace") as f:
                sys.stdout.write(f.read())
                f.seek(0)
                f.truncate()      # dnsmasq schreibt mit O_APPEND einfach am neuen Ende weiter
    elif cmd == "status":
        print(json.dumps({"ok": True, "running": running(), "enabled": enabled(), "configured": MAIN.exists(),
                          "blocklist": BLOCK.exists()}))
    else:
        fail(f"Unbekannter Befehl: {cmd}")


if __name__ == "__main__":
    main()
