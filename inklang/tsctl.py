#!/usr/bin/env python3
"""Hilfsprogramm für Tailscale (läuft per sudo als root, wird von install.sh nach
/usr/local/lib/spotify-eink/tsctl.py kopiert). Kennt nur drei feste Befehle, keine Argumente
von außen – die Webapp kann damit nichts anderes als Tailscale einrichten.

  tsctl.py install   Paketquelle von Tailscale eintragen, Tailscale installieren, dann wie setup
  tsctl.py setup     Tailscale-Dienst starten (auch beim Booten) und Inklangs Benutzer
                     als „Operator“ eintragen – danach darf die Webapp ohne root
                     ein- und ausschalten (tailscale up/down/serve)
  tsctl.py status    Zustand als JSON

Alles Weitere (verbinden, trennen, HTTPS) macht die Webapp selbst als Operator.
"""
from __future__ import annotations

import json
import os
import pwd
import re
import shutil
import subprocess
import sys
from pathlib import Path

KEYRING = Path("/usr/share/keyrings/tailscale-archive-keyring.gpg")
SOURCES = Path("/etc/apt/sources.list.d/tailscale.list")
PKGS = "https://pkgs.tailscale.com/stable"


def out(ok: bool, **kw) -> None:
    print(json.dumps({"ok": ok, **kw}, ensure_ascii=False))
    sys.exit(0 if ok else 1)


def run(cmd: list[str], timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def operator() -> str:
    """Benutzer, der sudo aufgerufen hat (der Inklang-Dienst). root wird nie Operator."""
    name = os.environ.get("SUDO_USER", "")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", name) or name == "root":
        out(False, error="Unbekannter Benutzer – bitte über die Webapp aufrufen.")
    try:
        pwd.getpwnam(name)
    except KeyError:
        out(False, error="Unbekannter Benutzer.")
    return name


def os_release() -> dict:
    d = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            k, _, v = line.partition("=")
            d[k] = v.strip().strip('"')
    except OSError:
        pass
    return d


def fetch(url: str, dest: Path) -> None:
    r = run(["curl", "-fsSL", "--retry", "3", "-o", str(dest), url], timeout=120)
    if r.returncode:
        out(False, error=f"Download fehlgeschlagen: {url} ({r.stderr.strip()[:200]})")


def install() -> None:
    if not shutil.which("tailscale"):
        osr = os_release()
        distro = "raspbian" if osr.get("ID") == "raspbian" else "debian"   # 32-bit Raspberry Pi OS heißt raspbian
        code = osr.get("VERSION_CODENAME", "")
        if not re.fullmatch(r"[a-z]{3,20}", code):
            out(False, error="Unbekannte Systemversion – Tailscale bitte per SSH installieren (siehe Anleitung).")
        KEYRING.parent.mkdir(parents=True, exist_ok=True)
        fetch(f"{PKGS}/{distro}/{code}.noarmor.gpg", KEYRING)
        fetch(f"{PKGS}/{distro}/{code}.tailscale-keyring.list", SOURCES)
        os.chmod(KEYRING, 0o644)
        os.chmod(SOURCES, 0o644)
        r = run(["apt-get", "update", "-qq"])
        if r.returncode:
            out(False, error="apt-get update fehlgeschlagen: " + (r.stderr.strip().splitlines() or ["?"])[-1][:200])
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
        r = subprocess.run(["apt-get", "install", "-y", "-qq", "tailscale"], capture_output=True, text=True, timeout=900, env=env)
        if r.returncode:
            out(False, error="Installation fehlgeschlagen: " + (r.stderr.strip().splitlines() or ["?"])[-1][:200])
    setup()


def setup() -> None:
    user = operator()
    if not shutil.which("tailscale"):
        out(False, error="Tailscale ist nicht installiert.")
    r = run(["systemctl", "enable", "--now", "tailscaled"], timeout=60)
    if r.returncode:
        out(False, error="Tailscale-Dienst startet nicht: " + r.stderr.strip()[:200])
    for _ in range(20):                          # Dienst braucht einen Moment, bis er antwortet
        r = run(["tailscale", "set", f"--operator={user}"], timeout=15)
        if r.returncode == 0:
            out(True, operator=user)
        subprocess.run(["sleep", "0.5"])
    out(False, error="Operator konnte nicht gesetzt werden: " + r.stderr.strip()[:200])


def status() -> None:
    active = run(["systemctl", "is-active", "tailscaled"], timeout=10).stdout.strip() if shutil.which("systemctl") else ""
    out(True, installed=bool(shutil.which("tailscale")), daemon=active)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) == 2 else ""
    {"install": install, "setup": setup, "status": status}.get(cmd, lambda: out(False, error="Befehl: install | setup | status"))()
