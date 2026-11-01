"""Backup auf ein NAS (SMB/Windows-Freigabe) oder in einen eingehängten Ordner.

Gesichert werden: Verlauf (history.db), config.toml, settings.json, Benutzer (users.json) und die Spotify-Anmeldung.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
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
1. Inklang stoppen:   sudo systemctl stop spotify-eink
2. Dateien aus diesem ZIP in den Programmordner kopieren (z. B. ~/spotify-eink),
   vorhandene überschreiben.
3. Starten:                    sudo systemctl start spotify-eink
"""


MAC_RE = re.compile(r"^([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})$", re.I)


def parse_mac(s: str) -> bytes:
    m = MAC_RE.match((s or "").strip())
    if not m:
        raise BackupError("MAC-Adresse des NAS fehlt oder ist ungültig (Format 00:11:32:AB:CD:EF).")
    return bytes(int(x, 16) for x in m.groups())


def magic_packet(mac: bytes) -> bytes:
    """Wake-on-LAN: 6 × 0xFF, dann 16 × die MAC-Adresse."""
    return b"\xff" * 6 + mac * 16


def broadcast_addresses() -> list[str]:
    """Broadcast des Heimnetzes (z. B. 192.168.0.255) und zur Sicherheit 255.255.255.255."""
    out = []
    try:
        from .dns import network
        n = network()
        if n.get("ip"):
            out.append(str(ipaddress.ip_network(f"{n['ip']}/{n['prefix']}", strict=False).broadcast_address))
    except Exception:
        pass
    return out + ["255.255.255.255"]


def reachable(host: str, port: int = 445, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def mac_from_arp(ip: str) -> str | None:
    """MAC eines Geräts im Heimnetz aus der ARP-Tabelle des Pi (nur, wenn es gerade wach war)."""
    try:
        for line in Path("/proc/net/arp").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) >= 4 and f[0] == ip and f[3] != "00:00:00:00:00:00":
                return f[3].upper()
    except OSError:
        pass
    return None


class BackupError(Exception):
    pass


class Backup:
    def __init__(self, cfg: dict, hist, app_dir: Path):
        self.cfg, self.h, self.app_dir = cfg, hist, app_dir
        self.lock = threading.Lock()
        self.running = False
        self.step = ""             # z. B. "NAS wird geweckt …" (für die Webapp)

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
                for f in ("config.toml", "settings.json", ".spotify_cache", "users.json", "layouts.json"):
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
            woke = self.wake() if self.c.get("wol") else {}
            smb = self._smb()
            try:
                d = self._smb_dir(smb)
                probe = d + "\\.spotify-eink-test"
                with smb.open_file(probe, mode="wb") as fh:
                    fh.write(b"ok")
                smb.remove(probe)
            finally:
                self._smb_close(smb)
            pre = woke["message"] + " " if woke.get("woke") else ""
            return dict(ok=True, message=pre + f"Verbindung zu \\\\{self.c['host']}\\{self.c['share']} klappt, Schreiben erlaubt.")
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
                    if self.c.get("wol"):
                        self.wake()
                    self.step = "Sichere aufs NAS …"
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
            self.step = ""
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
        return dict(running=self.running, last=last, last_ok=last_ok, step=self.step)

    # ------------------------------------------------------------ Wake on LAN
    def _send_wol(self, pkt: bytes, ports=(9, 7)) -> int:
        sent = 0
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for addr in broadcast_addresses():
                for port in ports:
                    try:
                        s.sendto(pkt, (addr, port))
                        sent += 1
                    except OSError as e:
                        log.debug("WOL an %s:%d: %s", addr, port, e)
        return sent

    def wake(self, wait: bool = True) -> dict:
        """NAS per Wake on LAN wecken und warten, bis die Freigabe (Port 445) antwortet."""
        c = self.c
        host = (c.get("host") or "").strip()
        if host and reachable(host, timeout=1.5):
            return dict(ok=True, woke=False, message=f"{host} ist schon wach.")
        mac = parse_mac(c.get("wol_mac", ""))
        pkt = magic_packet(mac)
        if not self._send_wol(pkt):
            raise BackupError("Wake-on-LAN-Paket konnte nicht gesendet werden (kein Netzwerk?).")
        log.info("Wake on LAN an %s gesendet", ":".join(f"{b:02X}" for b in mac))
        if not wait or not host:
            return dict(ok=True, woke=True, message="Weckruf gesendet.")
        limit = int(c.get("wol_wait") or 180)
        t0 = last_send = time.time()
        try:
            while time.time() - t0 < limit:
                self.step = f"NAS wird geweckt … {int(time.time() - t0)} s"
                if reachable(host, timeout=2):
                    time.sleep(10)        # Port ist offen, Freigaben brauchen oft noch einen Moment
                    secs = int(time.time() - t0)
                    log.info("NAS %s nach %d s wach", host, secs)
                    return dict(ok=True, woke=True, seconds=secs, message=f"{host} ist nach {secs} Sekunden aufgewacht.")
                if time.time() - last_send > 30:     # Weckruf wiederholen, falls einer verloren ging
                    self._send_wol(pkt, ports=(9,))
                    last_send = time.time()
                time.sleep(3)
        finally:
            self.step = ""
        raise BackupError(f"Das NAS ist nach {limit} Sekunden nicht aufgewacht. Ist Wake on LAN am NAS eingeschaltet "
                          "und die MAC-Adresse richtig? Viele NAS wachen nur über das Netzwerkkabel auf, nicht per WLAN.")

    def find_mac(self) -> dict:
        """MAC-Adresse des NAS ermitteln – geht nur, solange es wach ist."""
        host = (self.c.get("host") or "").strip()
        if not host:
            raise BackupError("Zuerst die NAS-Adresse eintragen.")
        try:
            ip = socket.gethostbyname(host)
        except OSError as e:
            raise BackupError(f"NAS '{host}' nicht gefunden.") from e
        if not reachable(host, timeout=3):
            raise BackupError("Das NAS antwortet gerade nicht. Die MAC-Adresse lässt sich nur ermitteln, solange es wach ist.")
        mac = mac_from_arp(ip)
        if not mac:
            raise BackupError("MAC-Adresse nicht gefunden. Sie steht auch in der Fritz!Box unter Heimnetz → Netzwerk beim NAS.")
        return dict(ok=True, mac=mac, message=f"MAC-Adresse von {host}: {mac}")
