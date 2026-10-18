"""Backup auf ein NAS (SMB/Windows-Freigabe) oder in einen eingehängten Ordner.

Gesichert werden: Verlauf (history.db), config.toml, settings.json, Benutzer (users.json) und die Spotify-Anmeldung.
"""
from __future__ import annotations

import logging
import os
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)
PREFIX = "spotify-eink-backup-"

RESTORE_TXT = """Wiederherstellen
================
1. Spotify-Display stoppen:   sudo systemctl stop spotify-eink
2. Dateien aus diesem ZIP in den Programmordner kopieren (z. B. ~/spotify-eink),
   vorhandene überschreiben.
3. Starten:                    sudo systemctl start spotify-eink
"""


class BackupError(Exception):
    pass


class Backup:
    def __init__(self, cfg: dict, hist, app_dir: Path):
        self.cfg, self.h, self.app_dir = cfg, hist, app_dir
        self.lock = threading.Lock()
        self.running = False

    @property
    def c(self) -> dict:
        return self.cfg["backup"]

    # ------------------------------------------------------------ Archiv
    def make_archive(self, dest: Path) -> Path:
        name = f"{PREFIX}{socket.gethostname()}-{datetime.now():%Y-%m-%d_%H%M%S}.zip"
        path = dest / name
        with tempfile.TemporaryDirectory() as tmp:
            dbcopy = Path(tmp) / "history.db"
            if self.h is not None:          # konsistente Kopie, auch während geschrieben wird
                dst = sqlite3.connect(dbcopy)
                with self.h.lock:
                    self.h.db.backup(dst)
                dst.close()
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                if dbcopy.exists():
                    z.write(dbcopy, "history.db")
                for f in ("config.toml", "settings.json", ".spotify_cache", "users.json"):
                    if (self.app_dir / f).exists():
                        z.write(self.app_dir / f, f)
                acme = self.app_dir / "acme"             # HTTPS-Zertifikat und Let's-Encrypt-Konto
                if acme.is_dir():
                    for p in sorted(acme.rglob("*")):
                        if p.is_file():
                            z.write(p, str(p.relative_to(self.app_dir)))
                z.writestr("WIEDERHERSTELLEN.txt", RESTORE_TXT)
        return path

    # ------------------------------------------------------------ Ziele
    def _unc(self, *parts: str) -> str:
        sub = [p for p in self.c["path"].replace("/", "\\").split("\\") if p]
        return "\\\\" + "\\".join([self.c["host"], self.c["share"], *sub, *parts])

    def _smb(self):
        """Sitzung zum NAS öffnen (SMB 2/3 über smbprotocol – passt zu Synology, QNAP, Fritz!Box, Windows)."""
        try:
            import smbclient
        except ImportError as e:
            raise BackupError("Paket 'smbprotocol' fehlt – install.sh erneut ausführen.") from e
        c = self.c
        if not c["host"] or not c["share"]:
            raise BackupError("NAS-Adresse und Freigabe eintragen.")
        try:
            socket.gethostbyname(c["host"])
        except OSError as e:
            raise BackupError(f"NAS '{c['host']}' nicht gefunden. Probier die IP-Adresse statt des Namens.") from e
        try:
            smbclient.register_session(c["host"], username=c["user"] or None, password=c["password"] or None,
                                       connection_timeout=15)
        except Exception as e:
            name = type(e).__name__
            if "Logon" in name or "Authentication" in name or "Access" in name:
                raise BackupError("Anmeldung am NAS fehlgeschlagen – Benutzer und Passwort prüfen.") from e
            raise BackupError(f"Keine Verbindung zu {c['host']} (Port 445): {e}") from e
        return smbclient

    def _smb_close(self, smb) -> None:
        try:
            smb.delete_session(self.c["host"])
        except Exception:
            pass

    def _smb_dir(self, smb) -> str:
        root = "\\\\" + self.c["host"] + "\\" + self.c["share"]
        try:   # Freigabe zuerst prüfen – makedirs würde bei falscher Freigabe endlos suchen
            smb.listdir(root)
        except Exception as e:
            name, txt = type(e).__name__, str(e)
            if ("BadNetworkName" in name or "NotFound" in name or "0xc0000225" in txt or "0xc00000cc" in txt
                    or isinstance(e, FileNotFoundError)):
                raise BackupError(f"Freigabe '{self.c['share']}' gibt es auf dem NAS nicht.") from e
            if "AccessDenied" in name:
                raise BackupError(f"Kein Zugriff auf die Freigabe '{self.c['share']}'.") from e
            raise BackupError(f"Freigabe nicht lesbar: {e}") from e
        d = self._unc()
        if d != root:
            try:
                smb.makedirs(d, exist_ok=True)
            except Exception as e:
                if "AccessDenied" in type(e).__name__:
                    raise BackupError("Keine Schreibrechte auf der Freigabe.") from e
                raise
        return d

    def _folder(self) -> Path:
        f = Path(self.c["folder"] or "").expanduser()
        if not self.c["folder"]:
            raise BackupError("Zielordner eintragen (z. B. /mnt/nas/backups).")
        if not f.exists():
            raise BackupError(f"Ordner {f} existiert nicht. Ist das NAS eingehängt?")
        if not os.access(f, os.W_OK):
            raise BackupError(f"Keine Schreibrechte für {f}.")
        return f

    def list(self) -> list[dict]:
        if self.c["target"] == "folder":
            f = self._folder()
            return sorted(({"name": p.name, "size": p.stat().st_size, "time": p.stat().st_mtime}
                           for p in f.glob(PREFIX + "*.zip")), key=lambda x: x["name"], reverse=True)
        smb = self._smb()
        try:
            d = self._smb_dir(smb)
            out = []
            for e in smb.scandir(d):
                if e.name.startswith(PREFIX):
                    st = e.stat()
                    out.append({"name": e.name, "size": st.st_size, "time": st.st_mtime})
            return sorted(out, key=lambda x: x["name"], reverse=True)
        finally:
            self._smb_close(smb)

    def test(self) -> dict:
        try:
            if self.c["target"] == "folder":
                f = self._folder()
                probe = f / ".spotify-eink-test"
                probe.write_text("ok")
                probe.unlink()
                return dict(ok=True, message=f"Ordner {f} ist beschreibbar.")
            smb = self._smb()
            try:
                d = self._smb_dir(smb)
                probe = d + "\\.spotify-eink-test"
                with smb.open_file(probe, mode="wb") as fh:
                    fh.write(b"ok")
                smb.remove(probe)
            finally:
                self._smb_close(smb)
            return dict(ok=True, message=f"Verbindung zu \\\\{self.c['host']}\\{self.c['share']} klappt, Schreiben erlaubt.")
        except BackupError as e:
            return dict(ok=False, message=str(e))
        except Exception as e:
            return dict(ok=False, message=f"Fehler: {e}")

    # ------------------------------------------------------------ Ausführen
    def run(self, reason: str = "manuell") -> dict:
        if not self.lock.acquire(blocking=False):
            return dict(ok=False, message="Ein Backup läuft bereits.")
        self.running = True
        t0 = time.time()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                arc = self.make_archive(Path(tmp))
                size = arc.stat().st_size
                deleted, warnings = [], []
                if self.c["target"] == "folder":
                    f = self._folder()
                    shutil.copy2(arc, f / arc.name)
                    old = sorted(f.glob(PREFIX + "*.zip"), key=lambda p: p.name, reverse=True)[int(self.c["keep"]):]
                    for p in old:
                        try:
                            p.unlink()
                            deleted.append(p.name)
                        except OSError as e:
                            warnings.append(f"{p.name} nicht gelöscht: {e}")
                    where = str(f)
                else:
                    smb = self._smb()
                    try:
                        d = self._smb_dir(smb)
                        with open(arc, "rb") as src, smb.open_file(d + "\\" + arc.name, mode="wb") as dst:
                            shutil.copyfileobj(src, dst, 1024 * 1024)
                        names = sorted((n for n in smb.listdir(d) if n.startswith(PREFIX)), reverse=True)
                        for n in names[int(self.c["keep"]):]:
                            try:   # Aufräumen darf das gelungene Backup nicht zum Fehler machen
                                smb.remove(d + "\\" + n)
                                deleted.append(n)
                            except Exception as e:
                                warnings.append(f"{n} nicht gelöscht ({type(e).__name__})")
                    finally:
                        self._smb_close(smb)
                    where = d
            msg = f"Gesichert: {arc.name} ({size / 1e6:.1f} MB)"
            if warnings:
                msg += f". Alte Backups konnten nicht gelöscht werden ({len(warnings)}), bitte Rechte auf dem NAS prüfen."
                log.warning("Backup-Aufräumen: %s", "; ".join(warnings))
            result = dict(ok=True, name=arc.name, size=size, where=where, deleted=deleted, warnings=warnings,
                          reason=reason, time=time.time(), seconds=round(time.time() - t0, 1), message=msg)
            log.info("Backup (%s): %s nach %s, %d alte gelöscht", reason, arc.name, where, len(deleted))
        except Exception as e:
            msg = str(e) if isinstance(e, BackupError) else f"Fehler: {e}"
            log.warning("Backup (%s) fehlgeschlagen: %s", reason, msg)
            result = dict(ok=False, message=msg, reason=reason, time=time.time())
        finally:
            self.running = False
            self.lock.release()
        if self.h is not None:
            self.h.set("backup_last", result)
            if result["ok"]:
                self.h.set("backup_last_ok", result)
                self.h.set("backup_last_month", datetime.now().strftime("%Y-%m"))   # zählt für diesen Monat
        return result

    def status(self) -> dict:
        last = self.h.get("backup_last") if self.h is not None else None
        last_ok = self.h.get("backup_last_ok") if self.h is not None else None
        return dict(running=self.running, last=last, last_ok=last_ok)
