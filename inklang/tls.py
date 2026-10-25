"""HTTPS mit echtem Let's-Encrypt-Zertifikat – ohne offenen Port im Router.

Ablauf:
- acme.sh (wird bei Bedarf nach lib/acme.sh geholt, läuft ohne root) beweist Let's Encrypt über einen
  kurzen TXT-Eintrag beim DNS-Anbieter (deSEC, dynv6, ipv64, DuckDNS, Cloudflare), dass dir die
  Adresse gehört. Der Pi muss dafür aus dem Internet NICHT erreichbar sein.
- Optional zeigt die Adresse öffentlich auf die Heimnetz-IP des Pi (deSEC, DuckDNS), damit sie auch
  ohne den DNS-Server des Pi im Heimnetz funktioniert.
- Erneuerung: täglich vom Zeitplaner (acme.sh entscheidet, ob fällig – etwa 30 Tage vor Ablauf).
  Der laufende HTTPS-Server lädt das neue Zertifikat ohne Neustart.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import ssl
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

ACME_VERSION = "3.1.6"
ACME_REPO = "https://github.com/acmesh-official/acme.sh"

PROVIDERS = {
    # key: Anzeigename, acme.sh-Hook, Umgebungsvariable für den Token, Hinweis wo es den Token gibt
    "desec": dict(name="deSEC (dedyn.io)", hook="dns_desec", env="DEDYN_TOKEN",
                  token_hint="desec.io → Token Management → +", can_point=True),
    "dynv6": dict(name="dynv6", hook="dns_dynv6", env="DYNV6_TOKEN",
                  token_hint="dynv6.com → Keys → REST API Token", can_point=False),
    "ipv64": dict(name="ipv64.net", hook="dns_ipv64", env="IPv64_Token",
                  token_hint="ipv64.net → Account → API-Key", can_point=False),
    "duckdns": dict(name="DuckDNS", hook="dns_duckdns", env="DuckDNS_Token",
                    token_hint="duckdns.org → oben auf der Seite „token“", can_point=True),
    "cloudflare": dict(name="Cloudflare (eigene Domain)", hook="dns_cf", env="CF_Token",
                       token_hint="Cloudflare → My Profile → API Tokens → „Edit zone DNS“", can_point=False),
}
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def valid_domain(d: str) -> bool:
    return bool(DOMAIN_RE.match(d or ""))


def cert_info(path: Path) -> dict | None:
    """Ablaufdatum, Namen und Aussteller aus einer PEM-Datei."""
    try:
        from cryptography import x509
        c = x509.load_pem_x509_certificate(path.read_bytes())
        try:
            names = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        except x509.ExtensionNotFound:
            names = []
        end = c.not_valid_after_utc.timestamp()
        issuer = ", ".join(a.value for a in c.issuer if a.oid == x509.oid.NameOID.ORGANIZATION_NAME) or c.issuer.rfc4514_string()
        cn = ", ".join(a.value for a in c.issuer if a.oid == x509.oid.NameOID.COMMON_NAME)
        return dict(not_after=end, days_left=int((end - time.time()) // 86400), names=list(names),
                    issuer=f"{issuer} ({cn})" if cn else issuer)
    except Exception as e:
        log.debug("Zertifikat nicht lesbar: %s", e)
        return None


class Tls:
    def __init__(self, cfg: dict, app_dir: Path, on_change=None):
        self.cfg = cfg
        self.dir = Path(app_dir)
        self.home = self.dir / "acme"                # Konto, Token und Zertifikate (nicht im Repository)
        self.acme_dir = self.dir / "lib" / "acme.sh"
        self.on_change = on_change or (lambda: None)  # z. B. HTTPS-Server neu laden
        self.lock = threading.Lock()
        self.busy = False
        self.log: list[str] = []
        self.error = ""
        self.last_ok = ""
        self.point_result = ""

    @property
    def c(self) -> dict:
        return self.cfg["https"]

    # ------------------------------------------------------------ Dateien
    def cert_paths(self, domain: str | None = None) -> tuple[Path, Path]:
        d = domain or self.c.get("domain") or "_"
        base = self.home / "certs" / f"{d}_ecc"
        return base / "fullchain.cer", base / f"{d}.key"

    def has_cert(self) -> bool:
        crt, key = self.cert_paths()
        return bool(self.c.get("domain")) and crt.exists() and key.exists()

    def info(self) -> dict | None:
        return cert_info(self.cert_paths()[0]) if self.has_cert() else None

    def ready(self) -> bool:
        """Eingeschaltet und ein gültiges Zertifikat für die eingestellte Adresse vorhanden."""
        i = self.info()
        return bool(self.c.get("enabled") and i and i["not_after"] > time.time()
                    and self.c["domain"] in (i["names"] or [self.c["domain"]]))

    def url(self) -> str:
        port = int(self.c.get("port", 443))
        return f"https://{self.c['domain']}" + ("" if port == 443 else f":{port}")

    def ssl_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        crt, key = self.cert_paths()
        ctx.load_cert_chain(str(crt), str(key))
        return ctx

    def reload_into(self, ctx: ssl.SSLContext) -> None:
        """Neues Zertifikat in den laufenden Server laden – gilt ab der nächsten Verbindung."""
        crt, key = self.cert_paths()
        ctx.load_cert_chain(str(crt), str(key))

    # ------------------------------------------------------------ acme.sh
    def _log(self, line: str) -> None:
        line = line.rstrip()
        if not line:
            return
        # Token nie in Protokoll oder Webapp
        tok = self.c.get("token") or ""
        if tok:
            line = line.replace(tok, "•••")
        self.log = (self.log + [line])[-80:]

    def ensure_acme(self) -> Path:
        script = self.acme_dir / "acme.sh"
        if script.exists():
            return script
        if not shutil.which("curl") and not shutil.which("wget"):
            raise RuntimeError("Für Zertifikate wird curl gebraucht: sudo apt-get install -y curl")
        self._log(f"Lade acme.sh {ACME_VERSION} …")
        self.acme_dir.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", ACME_VERSION, ACME_REPO, str(self.acme_dir)],
                           capture_output=True, text=True, timeout=300)
        if r.returncode or not script.exists():
            raise RuntimeError("acme.sh konnte nicht geladen werden: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        return script

    def _acme(self, *args: str, timeout: float = 1800) -> int:
        script = self.ensure_acme()
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.home, 0o700)
        p = PROVIDERS[self.c["provider"]]
        env = {**os.environ, "LANG": "C.UTF-8", "LE_WORKING_DIR": str(self.home)}
        if self.c.get("token"):
            env[p["env"]] = self.c["token"]
        cmd = ["bash", str(script), "--home", str(self.home), "--config-home", str(self.home),
               "--cert-home", str(self.home / "certs"), "--server", "letsencrypt", *args]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                                cwd=str(self.acme_dir))
        end = time.time() + timeout
        for line in proc.stdout:
            self._log(re.sub(r"^\[[^]]*\]\s*", "", line))     # Zeitstempel von acme.sh weg
            if time.time() > end:
                proc.kill()
                raise RuntimeError("acme.sh hat zu lange gebraucht")
        return proc.wait()

    # ------------------------------------------------------------ Öffentliche Aktionen
    def start_issue(self) -> bool:
        with self.lock:
            if self.busy:
                return False
            self.busy, self.log, self.error, self.last_ok = True, [], "", ""
        threading.Thread(target=self._issue, name="tls-issue", daemon=True).start()
        return True

    def _issue(self) -> None:
        try:
            c = self.c
            if c["provider"] not in PROVIDERS:
                raise RuntimeError("Unbekannter Anbieter")
            if not valid_domain(c.get("domain", "")):
                raise RuntimeError("Bitte eine gültige Adresse eintragen, z. B. ben-eink.dedyn.io")
            if not c.get("token"):
                raise RuntimeError("Bitte den Token des Anbieters eintragen")
            if c.get("point_dns") and PROVIDERS[c["provider"]]["can_point"]:
                self.point_dns()
            self._log(f"Zertifikat für {c['domain']} anfordern (dauert 1–3 Minuten) …")
            rc = self._acme("--issue", "--dns", PROVIDERS[c["provider"]]["hook"], "-d", c["domain"],
                            "--keylength", "ec-256")
            if rc not in (0, 2):                     # 2 = noch gültig, nichts zu tun
                raise RuntimeError(self._acme_error() or f"acme.sh beendet mit Fehler {rc}")
            i = self.info()
            if not i:
                raise RuntimeError("Zertifikat wurde nicht gespeichert")
            self.last_ok = f"Zertifikat gültig bis {datetime.fromtimestamp(i['not_after']):%d.%m.%Y}."
            log.info("HTTPS: %s", self.last_ok)
            self.on_change()
        except Exception as e:
            self.error = str(e)
            log.error("HTTPS-Zertifikat: %s", e)
        finally:
            self.busy = False

    def _acme_error(self) -> str:
        for line in reversed(self.log):
            low = line.lower()
            if "error" in low or "invalid" in low or "unauthorized" in low or "failed" in low:
                return line[:240]
        return ""

    def renew(self) -> bool:
        """Täglich: acme.sh erneuert nur, wenn fällig. True, wenn sich das Zertifikat geändert hat."""
        if not self.has_cert() or self.busy:
            return False
        crt = self.cert_paths()[0]
        before = crt.stat().st_mtime
        with self.lock:
            self.busy = True
        try:
            rc = self._acme("--cron")
            if rc:
                log.warning("HTTPS: Erneuerung meldet Fehler %s: %s", rc, self._acme_error())
        except Exception as e:
            log.warning("HTTPS: Erneuerung fehlgeschlagen: %s", e)
        finally:
            self.busy = False
        changed = crt.exists() and crt.stat().st_mtime != before
        if changed:
            log.info("HTTPS: Zertifikat erneuert")
            self.on_change()
        return changed

    def point_dns(self, ip: str | None = None) -> str:
        """Öffentlichen DNS-Eintrag der Adresse auf die Heimnetz-IP des Pi setzen (deSEC, DuckDNS)."""
        from .core import lan_ip
        c = self.c
        ip = ip or lan_ip()
        if c["provider"] == "desec":
            url = "https://update.dedyn.io/?" + urllib.parse.urlencode(dict(hostname=c["domain"], myipv4=ip, myipv6="preserve"))
            import base64
            basic = base64.b64encode(f"{c['domain']}:{c['token']}".encode()).decode()
            req = urllib.request.Request(url, headers={"Authorization": f"Basic {basic}"})
        elif c["provider"] == "duckdns":
            sub = c["domain"].removesuffix(".duckdns.org")
            url = "https://www.duckdns.org/update?" + urllib.parse.urlencode(dict(domains=sub, token=c["token"], ip=ip))
            req = urllib.request.Request(url)
        else:
            raise RuntimeError("Bei diesem Anbieter den A-Eintrag bitte selbst auf " + ip + " setzen")
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read(200).decode(errors="replace").strip()
        if not (body.startswith("good") or body.startswith("nochg") or body == "OK"):
            raise RuntimeError(f"Anbieter meldet: {body[:120]}")
        self.point_result = f"{c['domain']} zeigt jetzt auf {ip}."
        self._log(self.point_result)
        log.info("HTTPS: %s", self.point_result)
        return self.point_result

    def status(self) -> dict:
        i = self.info()
        return dict(providers={k: dict(name=v["name"], token_hint=v["token_hint"], can_point=v["can_point"])
                               for k, v in PROVIDERS.items()},
                    cert=i, ready=self.ready(), url=self.url() if self.c.get("domain") else "",
                    busy=self.busy, log=list(self.log), error=self.error, last_ok=self.last_ok,
                    point_result=self.point_result, acme_installed=(self.acme_dir / "acme.sh").exists())

    @staticmethod
    def utc(ts: float) -> str:
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()
