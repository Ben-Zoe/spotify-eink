"""Systemwerte des Raspberry Pi (funktioniert auch auf normalem Linux, dann teils ohne Werte)."""
from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text().strip().strip("\x00")
    except OSError:
        return None


_CPU_ZONES: list[str] | None = None


def _cpu_zones() -> list[str]:
    """Temperaturfühler der CPU. Pi: einer („cpu-thermal“). Allwinner A733 (Radxa Cubie A7Z):
    cpul_ (kleine Kerne) und cpub_ (große Kerne) – dort zählt der wärmere. Ohne Treffer: thermal_zone0."""
    global _CPU_ZONES
    if _CPU_ZONES is None:
        zones = []
        for z in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
            t = (_read(str(z / "type")) or "").lower()
            if "cpu" in t and "idle" not in t:
                zones.append(str(z / "temp"))
        _CPU_ZONES = zones or ["/sys/class/thermal/thermal_zone0/temp"]
    return _CPU_ZONES


def cpu_temp() -> float | None:
    vals = []
    for path in _cpu_zones():
        v = _read(path)
        if v and v.lstrip("-").isdigit():
            vals.append(int(v))
    return round(max(vals) / 1000, 1) if vals else None


def _meminfo() -> dict:
    out = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        k, _, v = line.partition(":")
        if v.strip().split():
            out[k] = int(v.strip().split()[0]) * 1024
    return out


def _wifi() -> dict | None:
    lines = (_read("/proc/net/wireless") or "").splitlines()[2:]
    for ln in lines:
        parts = ln.split()
        if len(parts) >= 4:
            try:
                quality = float(parts[2].rstrip("."))
                level = float(parts[3].rstrip("."))
            except ValueError:
                continue
            ssid = None
            try:
                ssid = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=2).stdout.strip() or None
            except Exception:
                pass
            return dict(interface=parts[0].rstrip(":"), quality=round(quality / 70 * 100), dbm=level, ssid=ssid)
    return None


THROTTLE_BITS = {
    0: "Unterspannung jetzt", 1: "Takt jetzt gedrosselt (Frequenz-Limit)", 2: "jetzt gedrosselt",
    3: "Temperatur-Limit jetzt aktiv",
    16: "Unterspannung seit dem Start aufgetreten", 17: "Frequenz-Limit seit dem Start aufgetreten",
    18: "Drosselung seit dem Start aufgetreten", 19: "Temperatur-Limit seit dem Start erreicht",
}


def throttled() -> dict | None:
    """vcgencmd get_throttled: Unterspannung ist beim Pi Zero die häufigste Ursache für Probleme."""
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
        val = int(out.strip().split("=")[1], 16)
    except Exception:
        return None
    return dict(raw=hex(val), ok=val == 0, issues=[txt for bit, txt in THROTTLE_BITS.items() if val & (1 << bit)])


def service_active(name: str) -> str | None:
    try:
        r = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() or None
    except Exception:
        return None


def collect(app_dir: Path) -> dict:
    mem = _meminfo()
    du = shutil.disk_usage(app_dir)
    up = _read("/proc/uptime")
    freq = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    os_name = None
    for line in (_read("/etc/os-release") or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            os_name = line.split("=", 1)[1].strip('"')
    rss = None
    for line in (_read("/proc/self/status") or "").splitlines():
        if line.startswith("VmRSS:"):
            rss = int(line.split()[1]) * 1024
    try:
        load = os.getloadavg()
    except OSError:
        load = None
    return dict(
        hostname=socket.gethostname(), model=_read("/proc/device-tree/model") or platform.machine(),
        os=os_name, kernel=platform.release(), python=platform.python_version(),
        uptime=float(up.split()[0]) if up else None, load=load, cpus=os.cpu_count(),
        cpu_temp=cpu_temp(), cpu_mhz=round(int(freq) / 1000) if freq and freq.isdigit() else None,
        mem_total=mem.get("MemTotal"), mem_available=mem.get("MemAvailable"),
        swap_total=mem.get("SwapTotal"), swap_free=mem.get("SwapFree"),
        disk_total=du.total, disk_free=du.free, app_rss=rss,
        wifi=_wifi(), throttled=throttled(),
        time=time.time(),
    )
