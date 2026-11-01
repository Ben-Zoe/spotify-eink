#!/usr/bin/env python3
"""Benutzer und Rollen der Webapp.

Rollen:  admin  – alles, inkl. System, DNS, Benutzerverwaltung
         member – alles außer System, DNS und Benutzerverwaltung
         guest  – nur „Jetzt“ (ansehen & steuern) und Musiksuche

Kommandozeile (z. B. wenn das Admin-Passwort vergessen wurde):
  .venv/bin/python users.py list
  .venv/bin/python users.py add NAME --role admin
  .venv/bin/python users.py passwd NAME
  .venv/bin/python users.py delete NAME
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

APP_DIR = Path(__file__).resolve().parents[1]
USERS_FILE = APP_DIR / "users.json"
THEMES = ("papier", "modern")          # Stil der Webapp
SCHEMES = ("auto", "light", "dark")    # Helligkeit; auto = wie das Gerät
SECRET_FILE = APP_DIR / ".secret_key"

ROLES = {"guest": 1, "member": 2, "admin": 3}
ROLE_LABEL = {"admin": "Admin", "member": "Mitglied", "guest": "Gast"}
NAME_RE = re.compile(r"^[A-Za-z0-9ÄÖÜäöüß._-]{2,32}$")
MIN_PASSWORD = 8


class UserError(ValueError):
    pass


def secret_key() -> bytes:
    """Schlüssel zum Signieren der Anmelde-Cookies (wird einmal erzeugt, bleibt geheim)."""
    if not SECRET_FILE.exists():
        SECRET_FILE.write_bytes(secrets.token_bytes(32))
        os.chmod(SECRET_FILE, 0o600)
    return SECRET_FILE.read_bytes()


class Users:
    def __init__(self, path: Path = USERS_FILE):
        self.path = path
        self.lock = threading.Lock()
        self._mtime = 0.0
        self._data = self._load()

    # ------------------------------------------------------------ Speicher
    def _fresh(self) -> None:
        """Änderungen von außen (z. B. `users.py passwd` per SSH) sofort übernehmen."""
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return
        if m != self._mtime:
            with self.lock:
                self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            self._mtime = self.path.stat().st_mtime
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {"users": []}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False))
        os.chmod(tmp, 0o600)          # enthält Passwort-Hashes
        tmp.replace(self.path)
        self._mtime = self.path.stat().st_mtime

    @staticmethod
    def public(u: dict) -> dict:
        return {k: u[k] for k in ("id", "name", "role", "created", "last_login", "theme", "scheme") if k in u} | \
               {"role_label": ROLE_LABEL[u["role"]]}

    # ------------------------------------------------------------ Abfragen
    def empty(self) -> bool:
        self._fresh()
        return not self._data["users"]

    def all(self) -> list[dict]:
        self._fresh()
        return [self.public(u) for u in sorted(self._data["users"], key=lambda u: (-ROLES[u["role"]], u["name"].lower()))]

    def get(self, uid: str | None) -> dict | None:
        self._fresh()
        return next((u for u in self._data["users"] if u["id"] == uid), None) if uid else None

    def by_name(self, name: str) -> dict | None:
        self._fresh()
        n = (name or "").strip().lower()
        return next((u for u in self._data["users"] if u["name"].lower() == n), None)

    def admins(self) -> int:
        return sum(1 for u in self._data["users"] if u["role"] == "admin")

    # ------------------------------------------------------------ Ändern
    @staticmethod
    def _check_password(pw: str) -> None:
        if len(pw or "") < MIN_PASSWORD:
            raise UserError(f"Das Passwort braucht mindestens {MIN_PASSWORD} Zeichen.")

    def add(self, name: str, password: str, role: str = "member") -> dict:
        name = (name or "").strip()
        if not NAME_RE.match(name):
            raise UserError("Der Name braucht 2–32 Zeichen: Buchstaben, Ziffern, Punkt, Minus oder Unterstrich.")
        if role not in ROLES:
            raise UserError("Unbekannte Rolle.")
        self._check_password(password)
        with self.lock:
            if self.by_name(name):
                raise UserError(f"„{name}“ gibt es schon.")
            u = dict(id=secrets.token_hex(8), name=name, role=role, pw=generate_password_hash(password),
                     ver=secrets.token_hex(4), created=time.time(), last_login=None)
            self._data["users"].append(u)
            self._save()
        return self.public(u)

    def set_password(self, uid: str, password: str) -> None:
        self._check_password(password)
        with self.lock:
            u = self.get(uid)
            if not u:
                raise UserError("Benutzer nicht gefunden.")
            u["pw"] = generate_password_hash(password)
            u["ver"] = secrets.token_hex(4)          # meldet alle anderen Geräte ab
            self._save()

    def set_role(self, uid: str, role: str) -> None:
        if role not in ROLES:
            raise UserError("Unbekannte Rolle.")
        with self.lock:
            u = self.get(uid)
            if not u:
                raise UserError("Benutzer nicht gefunden.")
            if u["role"] == "admin" and role != "admin" and self.admins() == 1:
                raise UserError("Es muss mindestens einen Admin geben.")
            u["role"] = role
            u["ver"] = secrets.token_hex(4)
            self._save()

    def delete(self, uid: str) -> None:
        with self.lock:
            u = self.get(uid)
            if not u:
                raise UserError("Benutzer nicht gefunden.")
            if u["role"] == "admin" and self.admins() == 1:
                raise UserError("Der letzte Admin kann nicht gelöscht werden.")
            self._data["users"].remove(u)
            self._save()

    def set_look(self, uid: str, theme: str | None, scheme: str | None) -> None:
        """Stil der Webapp für diesen Benutzer. None = Standard aus den Systemeinstellungen."""
        if theme not in (None, *THEMES) or scheme not in (None, *SCHEMES):
            raise UserError("Unbekannter Stil.")
        with self.lock:
            u = self.get(uid)
            if not u:
                raise UserError("Benutzer nicht gefunden.")
            for k, v in (("theme", theme), ("scheme", scheme)):
                if v is None:
                    u.pop(k, None)
                else:
                    u[k] = v
            self._save()

    def logout_everywhere(self, uid: str) -> None:
        with self.lock:
            u = self.get(uid)
            if u:
                u["ver"] = secrets.token_hex(4)
                self._save()

    def verify(self, name: str, password: str) -> dict | None:
        u = self.by_name(name)
        if not u:
            check_password_hash(generate_password_hash("x"), password or "")   # gleiche Rechenzeit, verrät keine Namen
            return None
        if not check_password_hash(u["pw"], password or ""):
            return None
        with self.lock:
            u["last_login"] = time.time()
            self._save()
        return u


class Throttle:
    """Schutz gegen Passwort-Raten: nach 5 Fehlversuchen in 10 Min. ist diese Adresse 5 Min. gesperrt."""

    def __init__(self, tries: int = 5, window: int = 600, block: int = 300):
        self.tries, self.window, self.block = tries, window, block
        self.fails: dict[str, list[float]] = {}
        self.blocked: dict[str, float] = {}
        self.lock = threading.Lock()

    def wait(self, ip: str) -> int:
        with self.lock:
            until = self.blocked.get(ip, 0)
            return max(0, int(until - time.time()))

    def fail(self, ip: str) -> None:
        now = time.time()
        with self.lock:
            f = [t for t in self.fails.get(ip, []) if now - t < self.window] + [now]
            self.fails[ip] = f
            if len(f) >= self.tries:
                self.blocked[ip] = now + self.block
                self.fails[ip] = []

    def ok(self, ip: str) -> None:
        with self.lock:
            self.fails.pop(ip, None)


# ------------------------------------------------------------------ Kommandozeile
def _cli() -> None:
    import argparse
    import getpass
    ap = argparse.ArgumentParser(description="Benutzer der Webapp verwalten")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("name")
    a.add_argument("--role", choices=list(ROLES), default="member")
    p = sub.add_parser("passwd")
    p.add_argument("name")
    d = sub.add_parser("delete")
    d.add_argument("name")
    args = ap.parse_args()
    us = Users()

    def ask() -> str:
        pw = getpass.getpass("Neues Passwort: ")
        if pw != getpass.getpass("Wiederholen: "):
            raise SystemExit("Die Passwörter stimmen nicht überein.")
        return pw

    try:
        if args.cmd == "list":
            for u in us.all():
                print(f"{u['name']:20} {u['role_label']}")
            if us.empty():
                print("Noch keine Benutzer. Beim ersten Öffnen der Webapp wird ein Admin angelegt.")
        elif args.cmd == "add":
            us.add(args.name, ask(), args.role)
            print(f"{args.name} angelegt ({ROLE_LABEL[args.role]}).")
        elif args.cmd in ("passwd", "delete"):
            u = us.by_name(args.name)
            if not u:
                raise SystemExit(f"„{args.name}“ gibt es nicht.")
            if args.cmd == "passwd":
                us.set_password(u["id"], ask())
                print("Passwort geändert, alle Geräte dieses Benutzers sind abgemeldet.")
            else:
                us.delete(u["id"])
                print(f"{args.name} gelöscht.")
    except UserError as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    _cli()
