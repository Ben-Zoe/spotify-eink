"""Updates per Knopf aus der Webapp.

Läuft komplett als normaler Benutzer (ohne root):
  git fetch → git pull --ff-only → Python-Pakete → Syntaxprüfung → App neu starten.
Geht etwas schief, wird auf die vorherige Version zurückgesetzt.

Teile, die root brauchen (DNS-Helfer, Dienst-Datei, sudo-Regel, WLAN-Einstellung), installiert
nur ``./update.sh`` per SSH. Ob sie veraltet sind, erkennt die App an einem Fingerabdruck,
den ``install.sh --system`` hinterlegt – die Webapp sagt dann Bescheid.
"""
from __future__ import annotations

import hashlib
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

CHECK_EVERY = 6 * 3600
STAMP = Path("/usr/local/lib/spotify-eink/system.stamp")
SYSTEM_FILES = ("inklang/dnsctl.py", "dnsctl.py", "inklang/tsctl.py", "inklang/osctl.py", "tools/sd-schonen.sh",
                "spotify-eink.service", "install.sh")


def system_fingerprint(app_dir: Path) -> str:
    """Muss exakt zu install.sh passen: dnsctl.py + tsctl.py + osctl.py + sd-schonen.sh + Dienst-Datei
    + Funktion install_system()."""
    h = hashlib.sha256()
    h.update((app_dir / "inklang" / "dnsctl.py").read_bytes())
    h.update((app_dir / "inklang" / "tsctl.py").read_bytes())
    h.update((app_dir / "inklang" / "osctl.py").read_bytes())
    h.update((app_dir / "tools" / "sd-schonen.sh").read_bytes())
    h.update((app_dir / "spotify-eink.service").read_bytes())
    lines, inside = [], False
    for line in (app_dir / "install.sh").read_text().splitlines():
        if line.startswith("install_system()"):
            inside = True
        if inside:
            lines.append(line + "\n")
            if line == "}":
                break
    h.update("".join(lines).encode())
    return h.hexdigest()


class Updater(threading.Thread):
    def __init__(self, app_dir: Path, stamp: Path = STAMP, restart=None, check_every: float = CHECK_EVERY):
        super().__init__(name="updater", daemon=True)
        self.dir = Path(app_dir)
        self.stamp = stamp
        self.check_every = check_every
        self.restart = restart or self._restart_self
        self.lock = threading.Lock()
        self.state = dict(checked_at=None, behind=0, commits=[], system_changes=False, error="", running=False,
                          step="", log=[], pinned=False, dirty=False, last_result="", action="update",
                          restarting=False)

    # ------------------------------------------------------------ Hilfen
    def _git(self, *args: str, timeout: float = 60) -> str:
        r = subprocess.run(["git", "-C", str(self.dir), *args], capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                               else f"git {args[0]} fehlgeschlagen")
        return r.stdout.strip()

    def _log(self, msg: str) -> None:
        log.info("Update: %s", msg)
        with self.lock:
            self.state["step"] = msg
            self.state["log"] = (self.state["log"] + [time.strftime("%H:%M:%S ") + msg])[-40:]

    def system_outdated(self) -> bool | None:
        """True: root-Teile passen nicht zur aktuellen Version (./update.sh nötig). None: unbekannt."""
        try:
            return self.stamp.read_text().strip() != system_fingerprint(self.dir)
        except OSError:
            return None

    def busy(self) -> dict | None:
        """Für den Sperrbildschirm der Webapp: läuft gerade ein Update (oder der Neustart danach)?"""
        with self.lock:
            if not (self.state["running"] or self.state["restarting"]):
                return None
            return dict(kind=self.state["action"], step=self.state["step"], log=list(self.state["log"])[-6:],
                        restarting=self.state["restarting"])

    def status(self) -> dict:
        with self.lock:
            s = dict(self.state, log=list(self.state["log"]), commits=list(self.state["commits"]))
        try:
            s["current"] = self._git("rev-parse", "--short", "HEAD", timeout=5)
            s["current_date"] = int(self._git("log", "-1", "--format=%ct", timeout=5))
        except Exception:
            s["current"], s["current_date"] = "", None
        try:
            from .core import version
            s["version"] = version()
        except Exception:
            s["version"] = s["current"]
        s["system_outdated"] = self.system_outdated()
        s["can_rollback"] = bool(self._previous())
        return s

    def _previous(self) -> str:
        p = self.dir / ".update_previous"
        return p.read_text().strip() if p.exists() else ""

    # ------------------------------------------------------------ Prüfen
    def check(self) -> dict:
        try:
            if subprocess.run(["git", "-C", str(self.dir), "symbolic-ref", "-q", "HEAD"], capture_output=True).returncode:
                with self.lock:
                    self.state.update(pinned=True, behind=0, commits=[], error="", checked_at=time.time())
                return self.status()
            self._git("fetch", "--quiet", "origin", timeout=90)
            behind = int(self._git("rev-list", "--count", "HEAD..@{u}") or 0)
            commits = []
            if behind:
                for line in self._git("log", "--format=%h%x1f%s%x1f%ct", "HEAD..@{u}").splitlines()[:30]:
                    h, subj, ct = line.split("\x1f")
                    commits.append(dict(hash=h, subject=subj, date=int(ct)))
            changed = set(self._git("diff", "--name-only", "HEAD", "@{u}").splitlines()) if behind else set()
            dirty = bool([ln for ln in self._git("status", "--porcelain", "--untracked-files=no").splitlines() if ln])
            with self.lock:
                self.state.update(behind=behind, commits=commits, system_changes=bool(changed & set(SYSTEM_FILES)),
                                  dirty=dirty, pinned=False, error="", checked_at=time.time())
        except Exception as e:
            log.warning("Update-Prüfung fehlgeschlagen: %s", e)
            with self.lock:
                self.state.update(error=str(e), checked_at=time.time())
        return self.status()

    def run(self) -> None:
        time.sleep(60)
        while True:
            if not self.state["running"]:
                self.check()
            time.sleep(self.check_every)

    # ------------------------------------------------------------ Installieren
    def start_install(self, target: str = "@{u}") -> bool:
        with self.lock:
            if self.state["running"]:
                return False
            self.state.update(running=True, log=[], error="", last_result="", step="",
                              action="update" if target == "@{u}" else "rollback")
        threading.Thread(target=self._install, args=(target,), name="update-install", daemon=True).start()
        return True

    def _install(self, target: str) -> None:
        old = ""
        try:
            old = self._git("rev-parse", "HEAD")
            if [ln for ln in self._git("status", "--porcelain", "--untracked-files=no").splitlines() if ln]:
                raise RuntimeError("Auf dem Pi wurden Programmdateien von Hand geändert – Update per SSH (git status).")
            req_before = (self.dir / "requirements.txt").read_bytes()
            if target == "@{u}":
                self._log("Neueste Version holen")
                self._git("fetch", "--quiet", "origin", timeout=90)
                self._git("merge", "--ff-only", "@{u}", timeout=60)
            else:
                self._log(f"Zurück auf {target[:7]}")
                self._git("reset", "--hard", target, timeout=60)
            new = self._git("rev-parse", "HEAD")
            if new == old:
                self._log("Schon aktuell")
                with self.lock:
                    self.state.update(running=False, last_result="Schon auf dem neuesten Stand.")
                return
            if (self.dir / "requirements.txt").read_bytes() != req_before:
                self._log("Python-Pakete aktualisieren (kann auf dem Pi Zero ein paar Minuten dauern)")
                r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "-q", "-r",
                                    str(self.dir / "requirements.txt")], capture_output=True, text=True, timeout=1800)
                if r.returncode:
                    raise RuntimeError("Pakete: " + ((r.stderr or r.stdout).strip().splitlines() or ["Fehler"])[-1])
            self._log("Programm prüfen")
            for f in sorted([*self.dir.glob("*.py"), *self.dir.glob("inklang/*.py")]):
                try:
                    compile(f.read_text(encoding="utf-8"), str(f), "exec")
                except SyntaxError as e:
                    raise RuntimeError(f"Fehler in {f.name}, Zeile {e.lineno}: {e.msg}") from None
            (self.dir / ".update_previous").write_text(old + "\n")
            hint = " Systemteile haben sich geändert – bitte einmal per SSH ./update.sh ausführen." \
                if self.system_outdated() else ""
            self._log("Fertig, App startet neu")
            with self.lock:
                self.state.update(running=False, last_result=f"Version {new[:7]} installiert.{hint}", behind=0, commits=[],
                                  restarting=True)
            threading.Timer(1.5, self._do_restart).start()
        except Exception as e:
            log.error("Update fehlgeschlagen: %s", e)
            msg = str(e)
            if old:
                try:
                    if self._git("rev-parse", "HEAD") != old:
                        self._git("reset", "--hard", old)
                        msg += " – vorherige Version wiederhergestellt."
                except Exception as e2:
                    msg += f" – Zurücksetzen fehlgeschlagen: {e2}"
            with self.lock:
                self.state.update(running=False, error=msg, last_result="")
            self._log("Abgebrochen")

    def start_rollback(self) -> bool:
        prev = self._previous()
        return bool(prev) and self.start_install(prev)

    def _do_restart(self) -> None:
        self.restart()
        # Läuft der Prozess danach noch (Demo-Modus), den Sperrbildschirm nicht ewig stehen lassen
        t = threading.Timer(60, lambda: self.state.update(restarting=False))
        t.daemon = True
        t.start()

    @staticmethod
    def _restart_self() -> None:
        # Sauber beenden (SIGTERM-Handler in main.py), systemd startet die App neu (Restart=always)
        os.kill(os.getpid(), signal.SIGTERM)
