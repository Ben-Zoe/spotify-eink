"""Fernzugriff über Tailscale: Inklang auch unterwegs erreichen, ohne Portfreigabe.

Root braucht nur das Einrichten (Paket installieren, Dienst starten, Inklangs Benutzer als
Operator eintragen) – das macht tsctl.py per sudo. Verbinden, Trennen und HTTPS über
`tailscale serve` laufen danach ohne root.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

HELPER = Path("/usr/local/lib/spotify-eink/tsctl.py")
URL_RE = re.compile(r"https://login\.tailscale\.com/\S+")
DENIED = ("access denied", "permission denied", "operator")


class Tailscale:
    def __init__(self, port: int, bin: str = "tailscale", helper: list[str] | None = None):
        self.port = int(port)
        self.bin = bin
        self.helper = helper or ["sudo", "-n", "/usr/bin/python3", str(HELPER)]
        self.lock = threading.Lock()
        self.job = {"kind": "", "error": "", "since": 0.0}   # laufende Aktion für die Anzeige
        self.serve_url = ""                                  # Link zum Freischalten von HTTPS im Tailnet
        self._up = None

    # ------------------------------------------------------------ Hilfen
    def installed(self) -> bool:
        return bool(shutil.which(self.bin))

    def helper_ok(self) -> bool:
        return self.helper[0] != "sudo" or HELPER.exists()

    def _ts(self, *args: str, timeout: float = 15) -> subprocess.CompletedProcess:
        return subprocess.run([self.bin, *args], capture_output=True, text=True, timeout=timeout)

    def _helper(self, cmd: str, timeout: float = 900) -> dict:
        try:
            r = subprocess.run([*self.helper, cmd], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Dauert zu lange – bitte später noch einmal versuchen."}
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            msg = (r.stderr or r.stdout).strip()
            if "password" in msg.lower() or "sudo" in msg.lower():
                msg = "Fehlende Rechte – einmal ./update.sh per SSH ausführen."
            return {"ok": False, "error": msg[:300] or "Unbekannter Fehler"}

    def _set_job(self, kind: str = "", error: str = "") -> None:
        self.job = {"kind": kind, "error": error, "since": time.time()}

    def _denied(self, r: subprocess.CompletedProcess) -> bool:
        return r.returncode != 0 and any(d in (r.stderr + r.stdout).lower() for d in DENIED)

    def _as_operator(self, *args: str, timeout: float = 20) -> subprocess.CompletedProcess:
        """tailscale-Befehl ohne root; fehlen die Rechte, einmal einrichten und neu versuchen."""
        r = self._ts(*args, timeout=timeout)
        if self._denied(r) and self.helper_ok():
            res = self._helper("setup", timeout=60)
            if res.get("ok"):
                r = self._ts(*args, timeout=timeout)
        return r

    # ------------------------------------------------------------ Zustand
    def status(self) -> dict:
        st = {"installed": self.installed(), "helper": self.helper_ok(), "job": dict(self.job),
              "state": "missing", "auth_url": "", "name": "", "dns": "", "ips": [], "tailnet": "",
              "https": False, "https_url": "", "serve_url": self.serve_url, "port": self.port}
        if not st["installed"]:
            return st
        try:
            r = self._ts("status", "--json", timeout=8)
            d = json.loads(r.stdout or "{}")
        except (subprocess.TimeoutExpired, ValueError, OSError):
            d = {}
        backend = d.get("BackendState", "")
        st["state"] = {"Running": "on", "NeedsLogin": "login", "NeedsMachineAuth": "approve",
                       "Stopped": "off", "Starting": "starting", "NoState": "starting"}.get(backend, "daemon")
        st["auth_url"] = d.get("AuthURL") or ""
        me = d.get("Self") or {}
        st["name"] = me.get("HostName", "")
        st["dns"] = (me.get("DNSName") or "").rstrip(".")
        st["ips"] = [ip for ip in (me.get("TailscaleIPs") or []) if "." in ip] + \
                    [ip for ip in (me.get("TailscaleIPs") or []) if ":" in ip]
        st["tailnet"] = (d.get("CurrentTailnet") or {}).get("Name", "")
        if st["state"] == "on":
            try:
                sv = json.loads(self._ts("serve", "status", "--json", timeout=8).stdout or "{}")
            except (subprocess.TimeoutExpired, ValueError, OSError):
                sv = {}
            st["https"] = bool(sv.get("Web"))
            if st["https"] and st["dns"]:
                st["https_url"] = f"https://{st['dns']}"
        if st["state"] == "on" and self.job["kind"] == "connect":
            self._set_job()
            st["job"] = dict(self.job)
        return st

    # ------------------------------------------------------------ Aktionen
    def install(self) -> dict:
        if self.job["kind"] == "install":
            return {"ok": True}
        if not self.helper_ok():
            return {"ok": False, "error": "Einmal ./update.sh per SSH ausführen, dann klappt die Installation per Knopf."}
        self._set_job("install")

        def work():
            res = self._helper("install", timeout=1200)
            if res.get("ok"):
                log.info("Tailscale installiert")
                self._set_job()
            else:
                log.warning("Tailscale-Installation: %s", res.get("error"))
                self._set_job(error=res.get("error", "Installation fehlgeschlagen"))
        threading.Thread(target=work, name="tailscale-install", daemon=True).start()
        return {"ok": True}

    def connect(self) -> dict:
        """Einschalten. Ist der Pi noch nicht angemeldet, liefert Tailscale einen Anmeldelink
        (erscheint in status()["auth_url"]); `tailscale up` wartet so lange im Hintergrund."""
        if not self.installed():
            return {"ok": False, "error": "Tailscale ist nicht installiert."}
        with self.lock:
            if self._up and self._up.poll() is None:
                return {"ok": True}
            # Der Pi ist bei Inklang selbst DNS-Server für das Heimnetz – Tailscale soll dessen
            # Einstellung nicht überschreiben. Für den Fernzugriff ist MagicDNS auf dem Pi unnötig.
            self._as_operator("set", "--accept-dns=false")
            self._set_job("connect")
            try:
                self._up = subprocess.Popen([self.bin, "up"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            except OSError as e:
                self._set_job(error=str(e))
                return {"ok": False, "error": str(e)}
            proc = self._up

        def wait():
            out = proc.communicate()[0] or ""
            if proc.returncode == 0:
                log.info("Tailscale verbunden")
                self._set_job()
            elif any(d in out.lower() for d in DENIED) and self.helper_ok() and self._helper("setup", timeout=60).get("ok"):
                with self.lock:
                    self._up = None
                self.connect()                      # Rechte waren noch nicht eingerichtet: nochmal
            else:
                msg = out.strip().splitlines()[-1] if out.strip() else f"Fehler {proc.returncode}"
                log.warning("Tailscale up: %s", out.strip()[-300:])
                self._set_job(error=msg[:300])
        threading.Thread(target=wait, name="tailscale-up", daemon=True).start()
        for _ in range(16):                         # kurz warten: fertig oder Anmeldelink da?
            time.sleep(0.25)
            if proc.poll() is not None:
                break
            if self.status().get("auth_url"):
                break
        return {"ok": True}

    def disconnect(self) -> dict:
        with self.lock:
            if self._up and self._up.poll() is None:
                self._up.terminate()
        r = self._as_operator("down")
        self._set_job()
        return {"ok": r.returncode == 0, "error": (r.stderr or r.stdout).strip()[:300]}

    def logout(self) -> dict:
        r = self._as_operator("logout", timeout=30)
        self._set_job()
        return {"ok": r.returncode == 0, "error": (r.stderr or r.stdout).strip()[:300]}

    def https(self, on: bool) -> dict:
        """HTTPS über Tailscale: https://<name>.<tailnet>.ts.net leitet auf die Webapp."""
        if not on:
            r = self._as_operator("serve", "--https=443", "off")
            if r.returncode != 0:
                r = self._as_operator("serve", "reset")
            self.serve_url = ""
            return {"ok": r.returncode == 0, "error": (r.stderr or r.stdout).strip()[:300]}
        rc, text = self._serve_on("--yes")
        if rc not in (0, None) and "not defined" in text:      # ältere Version kennt --yes nicht
            rc, text = self._serve_on()
        if rc not in (0, None) and any(d in text.lower() for d in DENIED) and self.helper_ok() \
                and self._helper("setup", timeout=60).get("ok"):
            rc, text = self._serve_on("--yes")
        m = URL_RE.search(text)
        if rc != 0 and m:                           # wartet, bis HTTPS im Tailnet freigeschaltet ist
            self.serve_url = m.group(0)
            return {"ok": False, "enable_url": self.serve_url,
                    "error": "HTTPS ist in deinem Tailnet noch nicht freigeschaltet."}
        self.serve_url = ""
        return {"ok": rc == 0, "error": text.strip()[:300] if rc else ""}

    def _serve_on(self, *extra: str) -> tuple[int | None, str]:
        """`tailscale serve --bg <port>` – bricht ab, sobald Tailscale einen Freischalt-Link zeigt
        (sonst würde es warten, bis jemand im Browser bestätigt). None = abgebrochen."""
        p = subprocess.Popen([self.bin, "serve", "--bg", *extra, str(self.port)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        lines: list[str] = []
        reader = threading.Thread(target=lambda: lines.extend(p.stdout), daemon=True)
        reader.start()
        end = time.time() + 25
        while time.time() < end and p.poll() is None and not URL_RE.search("".join(lines)):
            time.sleep(0.2)
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
            reader.join(1)
            return None, "".join(lines)
        reader.join(2)
        return p.returncode, "".join(lines)


class DemoTailscale(Tailscale):
    """Für --fake: spielt Installation, Anmeldung und HTTPS nach, ohne etwas anzufassen."""

    def __init__(self, port: int):
        super().__init__(port, bin="tailscale-demo", helper=["true"])
        self.s = {"installed": False, "state": "off", "logged_in": False, "https": False, "login_at": 0.0}

    def installed(self) -> bool:
        return self.s["installed"]

    def status(self) -> dict:
        s = self.s
        if s["state"] == "login" and time.time() - s["login_at"] > 12:   # „Anmeldung im Browser erledigt“
            s.update(state="on", logged_in=True)
            self._set_job()
        on = s["state"] == "on"
        return {"installed": s["installed"], "helper": True, "job": dict(self.job), "port": self.port,
                "state": s["state"] if s["installed"] else "missing",
                "auth_url": "https://login.tailscale.com/a/demo123" if s["state"] == "login" and s["login_at"] != float("inf") else "",
                "name": "inklang", "dns": "inklang.tail1234.ts.net" if on else "", "ips": ["100.101.102.103", "fd7a:115c:a1e0::1"] if on else [],
                "tailnet": "ben@example.com" if on else "", "https": on and s["https"],
                "https_url": "https://inklang.tail1234.ts.net" if on and s["https"] else "", "serve_url": ""}

    def install(self) -> dict:
        self._set_job("install")

        def work():
            time.sleep(4)
            self.s["installed"] = True
            self._set_job()
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def connect(self) -> dict:
        if self.s["logged_in"]:
            self.s["state"] = "on"
        else:
            self.s.update(state="login", login_at=time.time())
            self._set_job("connect")
        return {"ok": True}

    def disconnect(self) -> dict:
        self.s["state"] = "off"; self._set_job()
        return {"ok": True}

    def logout(self) -> dict:
        self.s.update(state="login", logged_in=False, https=False, login_at=float("inf")); self._set_job()
        return {"ok": True}

    def https(self, on: bool) -> dict:
        self.s["https"] = on
        return {"ok": True}
