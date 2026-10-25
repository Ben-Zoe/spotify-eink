#!/usr/bin/env python3
"""Einmaliger Spotify-Login – funktioniert ohne Browser auf dem Pi.

1. Skript starten, angezeigten Link am Handy/PC öffnen und einloggen.
2. Danach landet der Browser auf http://127.0.0.1:8888/callback?code=...
   Die Seite lädt NICHT – das ist richtig so.
3. Die komplette Adresse aus der Adresszeile kopieren und hier einfügen.
Das Token wird gespeichert und danach automatisch erneuert.
"""
from pathlib import Path

from .core import load_config, APP_DIR
from .spotify_client import make_auth


def main() -> None:
    cfg = load_config(APP_DIR / "config.toml")
    if not cfg["spotify"].get("client_id"):
        raise SystemExit("Bitte zuerst client_id und client_secret in config.toml eintragen.")

    auth = make_auth(cfg)
    print("\n1) Diesen Link im Browser (Handy oder PC) öffnen und einloggen:\n")
    print("   " + auth.get_authorize_url() + "\n")
    url = input("2) Adresse der Seite, auf der du danach landest, hier einfügen:\n> ").strip()
    code = auth.parse_response_code(url)
    auth.get_access_token(code, as_dict=False)
    print(f"\nFertig! Token gespeichert in {Path(cfg['spotify']['cache_path']).resolve()}")


if __name__ == "__main__":
    main()
