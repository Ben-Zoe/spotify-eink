"""Umzug: den kompletten Stand eines anderen Inklang (z. B. des alten Pi) übernehmen.

Ablauf auf dem neuen Gerät (Webapp → System → Umzug):
  1. beim alten Gerät mit einem Admin anmelden (Name/Passwort werden nicht gespeichert)
  2. dessen Export holen: GET /api/migrate/export – dasselbe ZIP wie ein Backup
     (Verlauf, config.toml, settings.json, Benutzer, Layouts, Spotify-Anmeldung, HTTPS) plus eigenes Bild
  3. prüfen (ZIP lesbar, Verlauf ist eine gültige Datenbank), den bisherigen Stand hier als ZIP sichern
  4. alles nach .import/ legen und Inklang neu starten – beim Start setzt apply_pending() die Dateien
     ein, bevor irgendetwas die Datenbank öffnet

Was dieses Gerät behält: alles zum Display ([display] in config.toml und settings.json – Modell, Pins,
Drehung, Layout) und das Wetter, wenn das alte Gerät keins eingestellt hatte. Alles andere kommt vom
alten Gerät, auch die Benutzer – danach mit den Zugangsdaten des alten Geräts anmelden.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import requests

log = logging.getLogger("spotify-eink")

FILES = ("history.db", "config.toml", "settings.json", ".spotify_cache", "users.json", "layouts.json")
PICTURES = ("cache/picture-original.jpg", "cache/picture.png")
KEEP_HERE = ("display",)          # Abschnitte, die zum Gerät gehören (config.toml und settings.json)
MAX_BYTES = 2 * 1024 ** 3


class MigrateError(Exception):
    pass


# ------------------------------------------------------------------ Export (altes Gerät)
def export(backup, app_dir: Path, version: str) -> Path:
    """ZIP für den Umzug in einem eigenen Temp-Ordner (Aufrufer löscht den Ordner)."""
    import socket
    tmp = Path(tempfile.mkdtemp(prefix="inklang-export-"))
    path = backup.make_archive(tmp)
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
        for rel in PICTURES:
            if (app_dir / rel).exists():
                z.write(app_dir / rel, rel)
        z.writestr("inklang-export.json", json.dumps({"host": socket.gethostname(), "version": version,
                                                      "time": time.time()}))
    return path


# ------------------------------------------------------------------ Zusammenführen
_HEAD = re.compile(r"^\s*\[\s*([A-Za-z0-9_.\-]+)\s*\]\s*(#.*)?$")


def _sections(text: str) -> list[tuple[str, list[str]]]:
    """TOML grob in Abschnitte zerlegen: [("", Kopfzeilen), ("display", [...]), ("display.pins", [...]), …]"""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines(keepends=True):
        m = _HEAD.match(line)
        if m and not line.lstrip().startswith("[["):
            out.append((m.group(1), [line]))
        else:
            out[-1][1].append(line)
    return out


def _is_kept(name: str) -> bool:
    return any(name == k or name.startswith(k + ".") for k in KEEP_HERE)


def merge_config(theirs: str, ours: str) -> str:
    """config.toml vom alten Gerät, aber [display] (und [display.*]) von hier."""
    keep = [(n, ls) for n, ls in _sections(ours) if n and _is_kept(n)]
    out, placed = [], False
    for name, lines in _sections(theirs):
        if name and _is_kept(name):
            if not placed:                       # an der Stelle des alten [display]-Abschnitts einsetzen
                for _, ls in keep:
                    out.extend(ls)
                placed = True
            continue
        out.extend(lines)
    if not placed and keep:
        if out and not out[-1].endswith("\n"):
            out.append("\n")
        out.append("\n")
        for _, ls in keep:
            out.extend(ls)
    return "".join(out)


def merge_settings(theirs: dict, ours: dict) -> dict:
    res = dict(theirs)
    for k in KEEP_HERE:
        if k in ours:
            res[k] = ours[k]
        else:
            res.pop(k, None)
    w_theirs, w_ours = theirs.get("weather") or {}, ours.get("weather") or {}
    if w_ours.get("lat") is not None and (not w_theirs.get("enabled") or w_theirs.get("lat") is None):
        res["weather"] = w_ours                  # Wetter gab es am alten Gerät (noch) nicht
    return res


def check_db(path: Path) -> int:
    """Gültige Inklang-Datenbank? Gibt die Zahl der Einträge im Verlauf zurück."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)   # legt keine -wal/-shm an
        try:
            ok = con.execute("PRAGMA quick_check").fetchone()[0]
            if ok != "ok":
                raise MigrateError(f"Der Verlauf vom alten Gerät ist beschädigt ({ok}).")
            return con.execute("SELECT COUNT(*) FROM plays").fetchone()[0]
        finally:
            con.close()
    except sqlite3.DatabaseError as e:
        raise MigrateError(f"Der Verlauf vom alten Gerät ist keine gültige Datenbank ({e}).")


# ------------------------------------------------------------------ beim Start einsetzen
def apply_pending(app_dir: Path) -> dict | None:
    """Liegt ein vorbereiteter Umzug in .import/, die Dateien jetzt einsetzen (vor dem Laden der Konfiguration)."""
    stage = app_dir / ".import"
    ready = stage / "ready.json"
    if not ready.exists():
        return None
    info = json.loads(ready.read_text())
    for rel in FILES + PICTURES:
        src = stage / rel
        if not src.exists():
            continue
        dst = app_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if rel == "history.db":
            for extra in ("history.db-wal", "history.db-shm"):
                (app_dir / extra).unlink(missing_ok=True)
        os.replace(src, dst)
        if rel in (".spotify_cache", "users.json", "settings.json", "config.toml"):
            os.chmod(dst, 0o600)
    if (stage / "acme").is_dir():
        shutil.rmtree(app_dir / "acme", ignore_errors=True)
        os.replace(stage / "acme", app_dir / "acme")
    info["applied"] = time.time()
    (app_dir / "cache").mkdir(exist_ok=True)
    (app_dir / "cache" / "import-result.json").write_text(json.dumps(info, ensure_ascii=False))
    shutil.rmtree(stage, ignore_errors=True)
    log.info("Umzug übernommen: Stand von %s (%s Einträge im Verlauf)", info.get("host") or info.get("source"),
             info.get("plays"))
    return info


def last_result(app_dir: Path) -> dict | None:
    try:
        return json.loads((app_dir / "cache" / "import-result.json").read_text())
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ Import (neues Gerät)
def normalize_url(s: str) -> str:
    s = (s or "").strip().rstrip("/")
    if not s:
        raise MigrateError("Adresse des alten Geräts fehlt.")
    if not re.match(r"^https?://", s):
        s = "http://" + s
    host = s.split("://", 1)[1]
    if ":" not in host.split("/")[0] and s.startswith("http://"):
        s += ":8080"                              # Standard-Port der Webapp
    return s


class Migrator:
    def __init__(self, shared, app_dir: Path, restart=None):
        self.shared, self.app_dir = shared, app_dir
        self.restart = restart                    # wird nach erfolgreicher Vorbereitung aufgerufen
        self.lock = threading.Lock()
        self.state = {"running": False, "step": "", "error": "", "got": 0, "size": 0}

    def status(self) -> dict:
        return {**self.state, "last": last_result(self.app_dir)}

    def _step(self, s: str) -> None:
        self.state["step"] = s
        log.info("Umzug: %s", s)

    def start(self, url: str, name: str, password: str, poweroff_source: bool = False) -> None:
        base = normalize_url(url)
        if not name or not password:
            raise MigrateError("Benutzername und Passwort eines Admins am alten Gerät angeben.")
        with self.lock:
            if self.state["running"]:
                raise MigrateError("Ein Umzug läuft bereits.")
            self.state = {"running": True, "step": "Verbinde …", "error": "", "got": 0, "size": 0, "source": base}
        threading.Thread(target=self._run, args=(base, name, password, poweroff_source), name="umzug",
                         daemon=True).start()

    def _run(self, base: str, name: str, password: str, poweroff_source: bool) -> None:
        work = Path(tempfile.mkdtemp(prefix="inklang-import-", dir=self.app_dir / "cache"))
        try:
            info = self._fetch_and_stage(base, name, password, work)
            if poweroff_source:
                self._step("Altes Gerät wird heruntergefahren")
                try:
                    self._session.post(base + "/api/system/action", json={"action": "poweroff"}, timeout=10)
                except requests.RequestException as e:
                    log.warning("Altes Gerät nicht heruntergefahren: %s", e)
            self._step("Inklang startet neu und übernimmt den Stand")
            self.state["done"] = info
            if self.restart:
                self.restart()
        except MigrateError as e:
            self.state["error"] = str(e)
            log.warning("Umzug abgebrochen: %s", e)
        except Exception as e:  # unerwartet: trotzdem sauber melden
            self.state["error"] = f"Unerwarteter Fehler: {e}"
            log.exception("Umzug abgebrochen")
        finally:
            self.state["running"] = False
            shutil.rmtree(work, ignore_errors=True)

    def _fetch_and_stage(self, base: str, name: str, password: str, work: Path) -> dict:
        s = self._session = requests.Session()
        self._step("Anmelden am alten Gerät")
        try:
            r = s.post(base + "/api/auth/login", json={"name": name, "password": password, "remember": False}, timeout=15)
        except requests.RequestException as e:
            raise MigrateError(f"Altes Gerät unter {base} nicht erreichbar ({type(e).__name__}). Adresse und Port prüfen.")
        if r.status_code != 200:
            try:
                msg = r.json().get("error")
            except ValueError:
                msg = None
            raise MigrateError(f"Anmeldung am alten Gerät fehlgeschlagen: {msg or r.status_code}")
        if not ((r.json().get("user") or {}).get("role") == "admin"):
            raise MigrateError("Dieser Benutzer ist am alten Gerät kein Admin.")

        self._step("Daten vom alten Gerät holen")
        zpath = work / "export.zip"
        try:
            with s.get(base + "/api/migrate/export", stream=True, timeout=(15, 300)) as r:
                if r.status_code == 404:
                    raise MigrateError("Das alte Gerät kennt den Umzug noch nicht – dort zuerst Inklang aktualisieren "
                                       "(System → Software → Jetzt aktualisieren) und dann noch einmal versuchen.")
                if r.status_code != 200:
                    raise MigrateError(f"Export am alten Gerät fehlgeschlagen ({r.status_code}).")
                self.state["size"] = int(r.headers.get("Content-Length") or 0)
                with zpath.open("wb") as f:
                    for chunk in r.iter_content(256 * 1024):
                        f.write(chunk)
                        self.state["got"] += len(chunk)
                        if self.state["got"] > MAX_BYTES:
                            raise MigrateError("Export ist unerwartet groß – abgebrochen.")
        except requests.RequestException as e:
            raise MigrateError(f"Übertragung abgebrochen ({type(e).__name__}).")

        self._step("Prüfen")
        stage = work / "stage"
        try:
            with zipfile.ZipFile(zpath) as z:
                names = set(z.namelist())
                if "history.db" not in names:
                    raise MigrateError("Im Export fehlt der Verlauf (history.db).")
                for n in names:                    # nur bekannte Dateien, keine Pfad-Tricks
                    if n in FILES or n in PICTURES or (n.startswith("acme/") and ".." not in n) or n == "inklang-export.json":
                        z.extract(n, stage)
        except zipfile.BadZipFile:
            raise MigrateError("Der Export ist kein gültiges ZIP.")
        plays = check_db(stage / "history.db")
        meta = {}
        if (stage / "inklang-export.json").exists():
            meta = json.loads((stage / "inklang-export.json").read_text())
            (stage / "inklang-export.json").unlink()

        self._step("Bisherigen Stand hier sichern")
        from .backup import Backup
        bk = Backup(self.shared.cfg, self.shared.history, self.app_dir)
        before = bk.make_archive(self.app_dir / "cache")
        safe = before.with_name("vor-umzug-" + before.name)
        before.rename(safe)

        self._step("Einstellungen zusammenführen")
        ours_cfg = self.app_dir / "config.toml"
        if (stage / "config.toml").exists() and ours_cfg.exists():
            (stage / "config.toml").write_text(merge_config((stage / "config.toml").read_text(), ours_cfg.read_text()))
        elif ours_cfg.exists():
            shutil.copy(ours_cfg, stage / "config.toml")
        ours_set = self.app_dir / "settings.json"
        try:
            ours = json.loads(ours_set.read_text()) if ours_set.exists() else {}
        except ValueError:
            ours = {}
        try:
            theirs = json.loads((stage / "settings.json").read_text()) if (stage / "settings.json").exists() else {}
        except ValueError:
            theirs = {}
        (stage / "settings.json").write_text(json.dumps(merge_settings(theirs, ours), indent=2, ensure_ascii=False))

        info = {"source": base, "host": meta.get("host", ""), "version": meta.get("version", ""),
                "exported": meta.get("time"), "plays": plays, "backup": str(safe.relative_to(self.app_dir)),
                "by": name}
        (stage / "ready.json").write_text(json.dumps(info, ensure_ascii=False))
        target = self.app_dir / ".import"
        shutil.rmtree(target, ignore_errors=True)
        os.replace(stage, target)
        return info
