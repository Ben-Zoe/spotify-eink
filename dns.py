"""DNS-Server für das Heimnetz (dnsmasq): eigene Namen, Werbeblocker, Statistik.

Die Webapp erzeugt nur Dateien in cache/dns/; übernommen werden sie vom Hilfsprogramm
dnsctl.py (per sudo), das jede Zeile gegen eine Positivliste prüft.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from pathlib import Path

log = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent
WORK = APP_DIR / "cache" / "dns"
HELPER = Path("/usr/local/lib/spotify-eink/dnsctl.py")
DOMAIN_RE = re.compile(r"^[a-z0-9_](?:[a-z0-9_-]{0,62})(?:\.[a-z0-9_](?:[a-z0-9_-]{0,62}))+$")
LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")

UPSTREAMS = {
    "quad9": ("Quad9", "Schweiz, filtert bekannte Schadseiten", ["9.9.9.9", "149.112.112.112"]),
    "cloudflare": ("Cloudflare", "sehr schnell", ["1.1.1.1", "1.0.0.1"]),
    "google": ("Google", "weit verbreitet", ["8.8.8.8", "8.8.4.4"]),
    "custom": ("Eigene", "eigene DNS-Server eintragen", []),
}
BLOCKLISTS = {
    "hagezi-light": ("HaGeZi Light", "Werbung & Tracking, sehr wenige Fehlalarme",
                     "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/light-onlydomains.txt"),
    "hagezi-multi": ("HaGeZi Normal", "empfohlen: Werbung, Tracking, Schadseiten",
                     "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/multi-onlydomains.txt"),
    "hagezi-pro": ("HaGeZi Pro", "strenger, gelegentlich muss man etwas erlauben",
                   "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/pro-onlydomains.txt"),
    "stevenblack": ("StevenBlack Unified", "Klassiker im hosts-Format",
                    "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts"),
}
NEVER_BLOCK = {"localhost", "localhost.localdomain", "local", "broadcasthost", "ip6-localhost", "ip6-loopback",
               "0.0.0.0", "spotify.com", "api.spotify.com", "accounts.spotify.com", "github.com",
               "raw.githubusercontent.com", "musicbrainz.org"}


# ------------------------------------------------------------------ Netz erkennen
def network() -> dict:
    """Schnittstelle, eigene IP, Netz und Router (Standard-Gateway) des Pi."""
    info = {"iface": "wlan0", "ip": None, "prefix": 24, "router": None, "domain": None}
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 2 and f[1] == "00000000":
                info["iface"] = f[0]
                info["router"] = socket.inet_ntoa(struct.pack("<L", int(f[2], 16)))
                break
    except OSError:
        pass
    try:
        out = subprocess.run(["ip", "-j", "-4", "addr", "show", "dev", info["iface"]], capture_output=True,
                             text=True, timeout=3).stdout
        a = json.loads(out)[0]["addr_info"][0]
        info["ip"], info["prefix"] = a["local"], a["prefixlen"]
    except Exception:
        from core import lan_ip
        info["ip"] = lan_ip()
    try:
        for line in Path("/etc/resolv.conf").read_text().splitlines():
            p = line.split()
            if len(p) >= 2 and p[0] in ("search", "domain") and LABEL_RE.match(p[1].lower()):
                info["domain"] = p[1].lower()
                break
    except OSError:
        pass
    return info


# ------------------------------------------------------------------ Mini-DNS-Abfrage
def dns_query(name: str, server: str = "127.0.0.1", port: int = 53, timeout: float = 2.0) -> dict:
    """Fragt einen DNS-Server direkt (ohne Zusatzpakete). Gibt Antwortcode und erste IPv4-Adresse zurück."""
    qid = random.randint(0, 65535)
    q = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    for part in name.strip(".").split("."):
        q += bytes([len(part)]) + part.encode()
    q += b"\x00" + struct.pack(">HH", 1, 1)
    t0 = time.time()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        try:
            s.sendto(q, (server, port))
            data, _ = s.recvfrom(2048)
        except OSError as e:
            return {"ok": False, "error": "keine Antwort" if isinstance(e, socket.timeout) else str(e)}
    ms = round((time.time() - t0) * 1000)
    rid, flags, qd, an = struct.unpack(">HHHH", data[:8])
    rcode = flags & 0x0F
    pos = 12
    for _ in range(qd):                              # Frage überspringen
        while data[pos]:
            pos += data[pos] + 1
        pos += 5
    ip = None
    for _ in range(an):
        if data[pos] & 0xC0 == 0xC0:
            pos += 2
        else:
            while data[pos]:
                pos += data[pos] + 1
            pos += 1
        typ, _cls, _ttl, ln = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        if typ == 1 and ln == 4:
            ip = socket.inet_ntoa(data[pos:pos + 4])
            break
        pos += ln
    return {"ok": rid == qid and rcode in (0, 3), "rcode": {0: "OK", 3: "NXDOMAIN"}.get(rcode, str(rcode)),
            "ip": ip, "ms": ms}


# ------------------------------------------------------------------ Blocklisten
def parse_list(text: str) -> set[str]:
    """Versteht hosts-Format (0.0.0.0 domain), reine Domainlisten, Wildcards (*.domain) und AdBlock (||domain^)."""
    out = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip().lower()
        if not line or line.startswith(("!", "[")):
            continue
        parts = line.split()
        d = parts[1] if len(parts) >= 2 and re.match(r"^[\d.:]+$", parts[0]) else parts[0]
        d = d.removeprefix("||").removeprefix("*.").rstrip("^").rstrip(".")
        if DOMAIN_RE.match(d) and d not in NEVER_BLOCK:
            out.add(d)
    return out


def minimize(domains: set[str]) -> list[str]:
    """Unterdomains entfernen, deren übergeordnete Domain ohnehin gesperrt ist (local=/x/ gilt für alles darunter)."""
    keep = []
    for d in sorted(domains, key=lambda x: x.count(".")):
        parts = d.split(".")
        if not any(".".join(parts[i:]) in domains for i in range(1, len(parts) - 1)):
            keep.append(d)
    return sorted(keep)


# ------------------------------------------------------------------ Verwaltung
class DnsManager(threading.Thread):
    def __init__(self, cfg: dict, hist, interval: int = 60, helper: list[str] | None = None, port: int = 53,
                 log_path: str = "/run/spotify-eink-dns/query.log"):
        super().__init__(name="dns", daemon=True)
        self.cfg, self.h, self.interval, self.port, self.log_path = cfg, hist, interval, port, log_path
        self.helper = helper or ["sudo", "-n", "/usr/bin/python3", str(HELPER)]
        self.lock = threading.Lock()
        self.busy = ""
        self.hours: dict[int, dict] = {}          # Stunde -> {q, b, dom, blk, cli}
        self.names: dict[str, tuple[str, float]] = {}
        self._restore_stats()

    @property
    def c(self) -> dict:
        return self.cfg["dns"]

    def available(self) -> bool:
        return self.helper[0] != "sudo" or HELPER.exists()

    def _ctl(self, *args: str, timeout: int = 60) -> dict:
        if not self.available():
            return {"ok": False, "error": "DNS-Hilfsprogramm fehlt. Bitte install.sh erneut ausführen."}
        try:
            r = subprocess.run([*self.helper, *args], capture_output=True, text=True, timeout=timeout)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        if args[0] == "drain-log":
            return {"ok": r.returncode == 0, "text": r.stdout}
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            return {"ok": False, "error": (r.stderr or r.stdout or "keine Antwort").strip()[:300]}

    # ------------------------------------------------------------ Konfiguration
    def upstream(self) -> list[str]:
        if self.c["upstream"] == "custom":
            out = []
            for x in re.split(r"[\s,;]+", self.c.get("custom_upstream") or ""):
                try:
                    out.append(str(ipaddress.ip_address(x)))
                except ValueError:
                    pass
            return out[:4] or UPSTREAMS["quad9"][2]
        return UPSTREAMS.get(self.c["upstream"], UPSTREAMS["quad9"])[2]

    def blocking_active(self) -> bool:
        return bool(self.c["blocking"]) and time.time() >= (self.h.get("dns_pause_until") or 0)

    def render(self, net: dict | None = None) -> str:
        net = net or network()
        c = self.c
        lines = ["# Spotify-Display DNS – automatisch erzeugt, Änderungen in der Webapp vornehmen",
                 f"port={self.port}", "domain-needed", "bogus-priv", "no-resolv", "local-service", "bind-dynamic",
                 "dns-loop-detect", "cache-size=10000", "log-queries", f"log-facility={self.log_path}"]
        lines += [f"server={ip}" for ip in self.upstream()]
        pi = (c.get("pi_name") or "").strip().lower()
        if pi and LABEL_RE.match(pi):
            lines.append(f"interface-name={pi},{net['iface']}")
        # HTTPS-Adresse (z. B. ben-eink.dedyn.io) im Heimnetz direkt auf den Pi zeigen lassen
        tls_name = str((self.cfg.get("https") or {}).get("domain") or "").strip().lower()
        if tls_name and tls_name != pi and LABEL_RE.match(tls_name):
            lines.append(f"interface-name={tls_name},{net['iface']}")
        for h in c.get("hosts") or []:
            n, ip = str(h.get("name", "")).strip().lower(), str(h.get("ip", "")).strip()
            try:
                ipaddress.ip_address(ip)
            except ValueError:
                continue
            if LABEL_RE.match(n):
                lines.append(f"host-record={n},{ip}")
        if c.get("forward_local") and net.get("router"):
            if net.get("domain"):                   # z. B. fritz.box -> Router fragen
                lines.append(f"server=/{net['domain']}/{net['router']}")
            if net.get("ip"):
                cidr = ipaddress.ip_network(f"{net['ip']}/{net['prefix']}", strict=False)
                lines.append(f"rev-server={cidr},{net['router']}")
        for d in c.get("allow") or []:
            d = d.strip().lower()
            if DOMAIN_RE.match(d):
                lines.append(f"server=/{d}/#")      # erlaubt: genauere Regel schlägt die Sperre
        return "\n".join(lines) + "\n"

    def apply(self) -> dict:
        WORK.mkdir(parents=True, exist_ok=True)
        stage = WORK / "stage"
        stage.mkdir(exist_ok=True)
        (stage / "spotify-eink.conf").write_text(self.render())
        block = stage / "block.conf"
        compiled = WORK / "blocked.txt"
        if self.blocking_active() and compiled.exists():
            allow = {d.strip().lower() for d in self.c.get("allow") or []}
            with open(compiled) as src, open(block, "w") as out:
                for d in src:
                    d = d.strip()
                    if d and d not in allow:
                        out.write(f"local=/{d}/\n")
        elif block.exists():
            block.unlink()
        res = self._ctl("apply", str(stage), timeout=120)
        if res.get("ok") and self.c["enabled"]:
            res = self._ctl("enable")
        elif res.get("ok") and not self.c["enabled"]:
            res = self._ctl("disable")
        self.h.set("dns_last_apply", dict(res, time=time.time()))
        log.info("DNS-Konfiguration übernommen: %s", res.get("error") or "ok")
        return res

    def status(self) -> dict:
        st = self._ctl("status") if self.available() else {"ok": False}
        meta = self.h.get("dns_lists") or {}
        return dict(available=self.available(), running=bool(st.get("running")), enabled=bool(st.get("enabled")),
                    configured=bool(st.get("configured")), net=network(), busy=self.busy,
                    lists=meta, pause_until=self.h.get("dns_pause_until") or 0,
                    last_apply=self.h.get("dns_last_apply"), port=self.port)

    def check(self) -> dict:
        pi = (self.c.get("pi_name") or "").strip().lower()
        out = {}
        if pi:
            out["local"] = dns_query(pi, port=self.port)
        out["internet"] = dns_query("example.com", port=self.port)
        if self.blocking_active() and (WORK / "blocked.txt").exists():
            with open(WORK / "blocked.txt") as f:
                sample = next((ln.strip() for ln in f if ln.strip()), None)
            if sample:
                out["block"] = dict(dns_query(sample, port=self.port), domain=sample)
        return out

    # ------------------------------------------------------------ Blocklisten
    def update_lists(self) -> dict:
        self.busy = "Blocklisten werden geladen"
        lists_dir = WORK / "lists"
        lists_dir.mkdir(parents=True, exist_ok=True)
        meta = self.h.get("dns_lists") or {}
        sources = [(k, BLOCKLISTS[k][2]) for k in self.c.get("lists") or [] if k in BLOCKLISTS]
        sources += [(f"url:{u}", u) for u in self.c.get("custom_lists") or [] if u.startswith("https://")]
        all_domains: set[str] = set()
        for key, url in sources:
            f = lists_dir / (re.sub(r"[^a-z0-9]+", "_", key.lower())[:60] + ".txt")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "spotify-eink-dns"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = r.read(40 * 1024 * 1024)
                f.write_bytes(data)
                meta[key] = dict(meta.get(key, {}), ok=True, time=time.time(), error=None)
            except Exception as e:
                meta[key] = dict(meta.get(key, {}), ok=False, error=str(e)[:200])
                log.warning("Blockliste %s: %s", key, e)
            if f.exists():
                doms = parse_list(f.read_text(errors="replace"))
                meta[key]["count"] = len(doms)
                all_domains |= doms
        own = {(self.c.get("pi_name") or "").lower()} | {str(h.get("name", "")).lower() for h in self.c.get("hosts") or []}
        final = minimize(all_domains - own)
        (WORK / "blocked.txt").write_text("\n".join(final) + "\n")
        meta = {k: v for k, v in meta.items() if k in dict(sources)}
        meta["_total"] = {"count": len(final), "time": time.time()}
        self.h.set("dns_lists", meta)
        self.busy = ""
        log.info("Blocklisten: %d Domains aus %d Listen", len(final), len(sources))
        return meta

    def pause(self, minutes: int) -> dict:
        self.h.set("dns_pause_until", time.time() + minutes * 60 if minutes else 0)
        return self.apply()

    # ------------------------------------------------------------ Statistik
    LINE = re.compile(r"dnsmasq\[\d+\]: (?:\d+ [\d.:a-fA-F]+/\d+ )?(query\[(\w+)\]|config) (\S+) (?:from|is) (\S+)")

    def drain(self) -> None:
        res = self._ctl("drain-log")
        if not res.get("ok") or not res.get("text"):
            return
        hour = int(time.time() // 3600)
        b = self.hours.setdefault(hour, {"q": 0, "b": 0, "dom": Counter(), "blk": Counter(), "cli": Counter()})
        for line in res["text"].splitlines():
            m = self.LINE.search(line)
            if not m:
                continue
            kind, name, val = m.group(1), m.group(3).lower(), m.group(4)
            if kind.startswith("query"):
                b["q"] += 1
                b["dom"][name] += 1
                b["cli"][val] += 1
            elif val == "NXDOMAIN" and "." in name and not name.endswith(".arpa"):
                b["b"] += 1
                b["blk"][name] += 1
        for k in ("dom", "blk", "cli"):              # Speicher begrenzen
            if len(b[k]) > 400:
                b[k] = Counter(dict(b[k].most_common(300)))
        cutoff = hour - 24
        for hh in [x for x in self.hours if x <= cutoff]:
            del self.hours[hh]

    def _restore_stats(self) -> None:
        try:
            snap = self.h.get("dns_stats") or {}
            for k, v in snap.items():
                self.hours[int(k)] = {"q": v["q"], "b": v["b"], "dom": Counter(v["dom"]), "blk": Counter(v["blk"]),
                                      "cli": Counter(v["cli"])}
        except Exception:
            self.hours = {}

    def _save_stats(self) -> None:
        self.h.set("dns_stats", {str(k): {"q": v["q"], "b": v["b"], "dom": dict(v["dom"].most_common(100)),
                                          "blk": dict(v["blk"].most_common(100)), "cli": dict(v["cli"].most_common(50))}
                                 for k, v in self.hours.items()})

    def client_name(self, ip: str) -> str:
        n = self.names.get(ip)
        if n and time.time() - n[1] < 3600:
            return n[0]
        try:
            name = socket.gethostbyaddr(ip)[0].split(".")[0]
        except OSError:
            name = ""
        self.names[ip] = (name, time.time())
        return name

    def stats(self) -> dict:
        now_h = int(time.time() // 3600)
        hours, dom, blk, cli = [], Counter(), Counter(), Counter()
        for h in range(now_h - 23, now_h + 1):
            b = self.hours.get(h)
            hours.append({"hour": h * 3600, "q": b["q"] if b else 0, "b": b["b"] if b else 0})
            if b:
                dom.update(b["dom"])
                blk.update(b["blk"])
                cli.update(b["cli"])
        q, bl = sum(x["q"] for x in hours), sum(x["b"] for x in hours)
        return dict(hours=hours, queries=q, blocked=bl, share=bl / q if q else 0, clients=len(cli),
                    top_domains=[{"name": k, "n": v} for k, v in dom.most_common(10)],
                    top_blocked=[{"name": k, "n": v} for k, v in blk.most_common(10)],
                    top_clients=[{"ip": k, "name": self.client_name(k), "n": v} for k, v in cli.most_common(8)])

    # ------------------------------------------------------------ Hintergrund
    def run(self) -> None:
        time.sleep(15)
        last_save = 0.0
        while True:
            try:
                if self.c["enabled"] and self.available():
                    self.drain()
                    if time.time() - last_save > 600:
                        self._save_stats()
                        last_save = time.time()
                    pu = self.h.get("dns_pause_until") or 0
                    if pu and time.time() >= pu:     # Pause vorbei -> Blocker wieder an
                        self.h.set("dns_pause_until", 0)
                        self.apply()
                    lists = self.h.get("dns_lists") or {}
                    age = time.time() - (lists.get("_total") or {}).get("time", 0)
                    if self.c["blocking"] and age > 7 * 86400 and time.localtime().tm_hour in (4, 5):
                        self.update_lists()
                        self.apply()
            except Exception:
                log.exception("DNS")
                self.busy = ""
            time.sleep(self.interval)


if __name__ == "__main__":   # kleiner Selbsttest: python3 dns.py example.com
    print(dns_query(sys.argv[1] if len(sys.argv) > 1 else "example.com",
                    server=os.environ.get("DNS", "127.0.0.1"), port=int(os.environ.get("PORT", "53"))))


class DemoDns(DnsManager):
    """Für --fake: tut so, als liefe dnsmasq, mit erfundener Statistik."""

    def available(self) -> bool:
        return True

    def _ctl(self, *args: str, timeout: int = 60) -> dict:
        if args[0] == "status":
            return {"ok": True, "running": bool(self.c["enabled"]), "enabled": bool(self.c["enabled"]), "configured": True}
        if args[0] == "drain-log":
            return {"ok": True, "text": ""}
        return {"ok": True, "running": bool(self.c["enabled"])}

    def check(self) -> dict:
        return {"local": {"ok": True, "rcode": "OK", "ip": network().get("ip") or "192.168.178.5", "ms": 1},
                "internet": {"ok": True, "rcode": "OK", "ip": "93.184.215.14", "ms": 18},
                "block": {"ok": True, "rcode": "NXDOMAIN", "ip": None, "ms": 0, "domain": "ads.doubleclick.net"}}

    def update_lists(self) -> dict:
        meta = {"hagezi-multi": {"ok": True, "count": 158809, "time": time.time()},
                "_total": {"count": 141220, "time": time.time()}}
        self.h.set("dns_lists", meta)
        return meta

    def seed(self) -> None:
        rnd = random.Random(3)
        now_h = int(time.time() // 3600)
        doms = ["api.spotify.com", "i.scdn.co", "www.google.com", "graph.facebook.com", "time.apple.com",
                "connectivitycheck.gstatic.com", "netflix.com", "fritz.box", "github.com", "wetter.com"]
        blk = ["ads.doubleclick.net", "app-measurement.com", "graph.instagram.com", "telemetry.microsoft.com",
               "googleads.g.doubleclick.net", "pagead2.googlesyndication.com", "events.redditmedia.com", "adservice.google.com"]
        cli = {"192.168.178.23": "iPhone-Ben", "192.168.178.31": "MacBook", "192.168.178.40": "Fernseher",
               "192.168.178.5": "eink", "192.168.178.52": "Lisa-Handy"}
        for h in range(now_h - 23, now_h + 1):
            hod = time.localtime(h * 3600).tm_hour
            base = 40 if 1 <= hod <= 6 else (420 if 18 <= hod <= 22 else 220)
            q = int(base * rnd.uniform(0.7, 1.3))
            b = int(q * rnd.uniform(0.12, 0.24))
            self.hours[h] = {"q": q, "b": b,
                             "dom": Counter({d: int(q * w) for d, w in zip(doms, [.2, .15, .1, .08, .06, .05, .05, .04, .03, .02])}),
                             "blk": Counter({d: int(b * w) for d, w in zip(blk, [.3, .2, .12, .1, .08, .07, .05, .03])}),
                             "cli": Counter({ip: int(q * w) for ip, w in zip(cli, [.35, .25, .2, .12, .08])})}
        self.names = {ip: (n, time.time() + 10 ** 9) for ip, n in cli.items()}
        self.update_lists()
