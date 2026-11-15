"""Wachhund und Blackbox.

1. Wachhund für systemd (WatchdogSec in spotify-eink.service): Inklang meldet sich alle 30 s bei
   systemd – aber nur, solange die Hauptschleife läuft und die Webapp antwortet. Hängt eins von
   beiden, bleibt die Meldung aus und systemd startet Inklang nach 3 Minuten neu.
2. Blackbox: jede Minute ein kleiner Schnappschuss (Arbeitsspeicher, Temperatur, Stromversorgung,
   WLAN, Netz). Endet Inklang nicht sauber – Pi hängt, Strom weg, Wachhund –, steht beim nächsten
   Start fest, was zuletzt los war. Die System-Seite zeigt das als „Unerwarteter Neustart“.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

BEAT_EVERY = 30          # s: Meldung an systemd
SNAP_EVERY = 60          # s: Blackbox-Schnappschuss
LOOP_STALE = 900         # s: so lange darf die Hauptschleife still sein (wartet nachts bis 5, bei Spotify-Sperre bis 10 Min)
WEB_FAILS = 3            # so oft hintereinander darf die Webapp nicht antworten
KEEP = 10                # so viele Vorfälle merken
NETWATCH_LOG = Path("/var/lib/inklang/netwatch.log")     # schreibt der WLAN-Wächter (install.sh)


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def boot_id() -> str:
    return _read("/proc/sys/kernel/random/boot_id")


def sd_notify(msg: str) -> bool:
    """Minimaler sd_notify (ohne systemd-Bibliothek). Ohne systemd: tut nichts."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
        return True
    except OSError:
        return False


def snapshot(shared) -> dict:
    from .sysinfo import _meminfo, _wifi, cpu_temp, throttled
    mem = _meminfo()
    th = throttled()
    wifi = _wifi()
    try:
        load = round(os.getloadavg()[0], 2)
    except OSError:
        load = None
    return dict(
        t=round(time.time()), boot=boot_id(), uptime=round(float((_read("/proc/uptime") or "0").split()[0])),
        mem_available=mem.get("MemAvailable"), mem_total=mem.get("MemTotal"),
        swap_used=(mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) if mem.get("SwapTotal") else None,
        load=load, temp=cpu_temp(), throttled=th["raw"] if th else None,
        wifi_dbm=wifi["dbm"] if wifi and wifi.get("dbm") else None, wlan=Path("/sys/class/net/wlan0").exists(),
        last_ok=round(shared.last_ok) if getattr(shared, "last_ok", 0) else None,
        mode=getattr(shared, "mode", ""), clean=False,
    )


def causes(s: dict) -> list[str]:
    """Was der letzte Schnappschuss über die Ursache verrät (Klartext für die System-Seite)."""
    out = []
    if s.get("unhealthy"):
        out.append(f"Inklang hing ({s['unhealthy']}) und wurde vom Wachhund neu gestartet")
    th = int(s["throttled"], 16) if s.get("throttled") else 0
    if th & 0x1 or th & 0x10000:
        out.append("Unterspannung: Netzteil oder Kabel liefern zu wenig Strom (5 V, mind. 2,5 A, kurzes Kabel)")
    if th & 0x8 or th & 0x80000 or (s.get("temp") or 0) >= 80:
        out.append(f"sehr heiß ({s.get('temp')} °C)")
    if s.get("mem_available") is not None and s["mem_available"] < 40 * 1024 * 1024:
        out.append(f"Arbeitsspeicher fast voll (nur {s['mem_available'] // 1048576} MB frei)")
    if s.get("wifi_dbm") is not None and s["wifi_dbm"] <= -78:
        out.append(f"WLAN-Signal sehr schwach ({s['wifi_dbm']:.0f} dBm)")
    if s.get("wlan") and s.get("wifi_dbm") is None:
        out.append("WLAN war nicht verbunden")
    if s.get("last_ok") and s["t"] - s["last_ok"] > 600:
        out.append("keine Verbindung zu Spotify seit " + time.strftime("%H:%M Uhr", time.localtime(s["last_ok"])))
    return out


def _prev_boot_log() -> list[str]:
    """Letzte Warnungen vor dem Neustart (braucht ein dauerhaftes Journal, richtet install.sh ein)."""
    try:
        r = subprocess.run(["journalctl", "-b", "-1", "-p", "warning", "-n", "12", "--no-pager", "-o", "short"],
                           capture_output=True, text=True, timeout=15)
        lines = [ln[:220] for ln in r.stdout.splitlines() if ln and not ln.startswith("-- ")]
        return lines[-12:]
    except Exception:
        return []


def outages(days: int = 14, path: Path = NETWATCH_LOG) -> list[dict]:
    """WLAN-Aussetzer aus dem Protokoll des WLAN-Wächters, neueste zuerst."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    since, out, cur = time.time() - days * 86400, [], None
    for ln in lines:
        parts = ln.split("|", 2)
        if len(parts) != 3 or not parts[0].isdigit():
            continue
        t, kind, text = int(parts[0]), parts[1], parts[2]
        if kind == "lost" or cur is None:
            if cur:      # kein „wieder da“ (z. B. Neustart dazwischen): Ende = letzter Eintrag, höchstens bis jetzt
                cur["end"], cur["open"] = cur["last"], True
                out.append(cur)
            cur = dict(start=t, end=None, last=t, steps=[], reboot=False)
        cur["last"] = t
        if kind == "ok":
            cur["end"] = t
            out.append(cur)
            cur = None
        elif kind != "lost":
            cur["steps"].append(text)
            cur["reboot"] = cur["reboot"] or kind == "reboot"
            if kind == "reboot":            # nach dem Neustart beginnt das Protokoll neu
                cur["end"], cur["open"] = t, True
                out.append(cur)
                cur = None
    if cur:
        out.append(cur)                     # läuft evtl. noch (end = None)
    return [o for o in reversed(out) if (o["end"] or o["last"]) >= since]


def protection() -> dict:
    """Welche Schutzmechanismen aktiv sind (fehlende richtet ./update.sh ein)."""
    return dict(app_watchdog=bool(os.environ.get("WATCHDOG_USEC")),
                netwatch=Path("/etc/systemd/system/inklang-netwatch.timer").exists(),
                hw_watchdog=Path("/etc/systemd/system.conf.d/90-inklang-watchdog.conf").exists(),
                journal=Path("/var/log/journal").is_dir())


class Health(threading.Thread):
    def __init__(self, shared, state_dir: Path, web_url: str | None = None):
        super().__init__(name="health", daemon=True)
        self.shared, self.web_url = shared, web_url
        self.file = state_dir / "health.json"
        self.incidents_file = state_dir / "incidents.json"
        state_dir.mkdir(parents=True, exist_ok=True)
        self.started = time.time()
        self.loop_beat = 0.0            # setzt die Hauptschleife bei jeder Runde
        self.web_fails = 0
        self.watchdog = bool(os.environ.get("WATCHDOG_USEC"))
        self._stop = threading.Event()
        self._check_previous()

    # ------------------------------------------------------------ Vorfälle
    def _check_previous(self) -> None:
        try:
            last = json.loads(self.file.read_text())
        except (OSError, ValueError):
            return
        if last.get("clean"):
            return
        pi = last.get("boot") and last["boot"] != boot_id()
        inc = dict(time=last.get("t"), detected=round(time.time()), kind="pi" if pi else "app",
                   last=last, causes=causes(last), log=_prev_boot_log() if pi else [])
        when = time.strftime("%d.%m. %H:%M", time.localtime(last.get("t") or 0))
        log.warning("Unerwarteter Neustart erkannt (%s, letzter Stand %s)%s",
                    "Pi neu gestartet" if pi else "nur Inklang neu gestartet", when,
                    ": " + "; ".join(inc["causes"]) if inc["causes"] else "")
        items = self.incidents()
        items.insert(0, inc)
        self._write(self.incidents_file, items[:KEEP])

    def incidents(self) -> list[dict]:
        try:
            return json.loads(self.incidents_file.read_text())
        except (OSError, ValueError):
            return []

    def dismiss(self) -> None:
        items = self.incidents()
        for i in items:
            i["seen"] = True
        self._write(self.incidents_file, items)

    @staticmethod
    def _write(path: Path, data) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(path)

    # ------------------------------------------------------------ Laufend
    def beat(self) -> None:
        self.loop_beat = time.time()

    def _web_ok(self) -> bool:
        if not self.web_url:
            return True
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # nie über einen Proxy
            with opener.open(self.web_url, timeout=5) as r:
                return r.status == 200
        except Exception:
            return False

    def healthy(self) -> tuple[bool, str]:
        now = time.time()
        ref = self.loop_beat or self.started
        if now - ref > (LOOP_STALE if self.loop_beat else 300):
            return False, f"Hauptschleife seit {int(now - ref)} s still"
        if self.web_fails >= WEB_FAILS:
            return False, "Webapp antwortet nicht"
        return True, ""

    def run(self) -> None:
        last_snap, warned = 0.0, False
        while not self._stop.is_set():
            now = time.time()
            self.web_fails = 0 if self._web_ok() else self.web_fails + 1
            ok, why = self.healthy()
            if ok:
                sd_notify("WATCHDOG=1")
                warned = False
            elif not warned:
                warned = True
                log.error("Wachhund: %s – %s", why,
                          "systemd startet Inklang gleich neu" if self.watchdog else "kein systemd-Wachhund aktiv")
                last_snap = 0.0                  # Grund sofort in die Blackbox
            if self._stop.is_set():              # gerade sauber beendet: Markierung nicht überschreiben
                break
            if now - last_snap >= SNAP_EVERY:
                last_snap = now
                try:
                    s = snapshot(self.shared)
                    if not ok:
                        s["unhealthy"] = why
                    self._write(self.file, s)
                except Exception:
                    log.debug("Blackbox-Schnappschuss fehlgeschlagen", exc_info=True)
            self._stop.wait(BEAT_EVERY)

    def stop_clean(self) -> None:
        """Beim normalen Beenden: als sauber markieren, damit der nächste Start keinen Vorfall meldet."""
        self._stop.set()
        try:
            s = snapshot(self.shared)
            s["clean"] = True
            self._write(self.file, s)
        except Exception:
            pass
        if getattr(self.shared, "wlan", None):      # WLAN-Verlauf seit dem letzten Speichern nicht verlieren
            self.shared.wlan.save()
