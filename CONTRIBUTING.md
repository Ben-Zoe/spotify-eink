# Mitmachen & Entwickeln

## Ohne Pi testen

```bash
pip install pillow spotipy flask qrcode smbprotocol websocket-client
python main.py --fake --preview live.png
```

- Webapp unter <http://localhost:8080>, beim ersten Öffnen ein Admin-Konto anlegen.
- `--fake` simuliert Spotify, gut ein Jahr Verlauf, Neuheiten, Discover Weekly/Release Radar und einen DNS-Server mit Statistik. Es wird nichts an Spotify gesendet.
- `live.png` zeigt jederzeit, was gerade auf dem E-Ink-Display stünde.
- Einzelne Display-Bildschirme: `python main.py --demo music|podcast|paused|sleep|night|weekly|error --preview bild.png`

## Vor jedem Commit

```bash
python -m pyflakes *.py inklang/   # keine ungenutzten Importe, keine Tippfehler in Namen
python -m compileall -q inklang *.py
bash -n install.sh update.sh setup_connect.sh soloist_run.sh soloist_update.sh
```

Danach einmal `--fake` starten und die geänderten Seiten im Browser durchklicken (Handy-Breite und Desktop).

## Aufbau

Der Python-Code liegt im Paket `inklang/` und importiert sich untereinander relativ (`from .core import …`). Im Projektordner liegen nur die Startpunkte `main.py`, `auth.py`, `users.py`, die Shell-Skripte und die Daten. Module mit eigener Kommandozeile startet man aus dem Projektordner mit `-m`, z. B. `.venv/bin/python -m inklang.eq install`. Ausnahmen sind `inklang/dnsctl.py` und `inklang/tsctl.py`: Sie laufen als root für sich allein und dürfen nichts aus dem Paket importieren.

## Regeln

- Persönliches gehört nie ins Repository: `config.toml`, `settings.json`, `users.json`, `.secret_key`, `.spotify_cache`, `history.db` stehen in `.gitignore`.
- Texte in der Webapp und auf dem Display sind deutsch, in normaler Sprache, ohne Fachjargon.
- Neue Einstellungen: Standardwert in `inklang/core.py` (`DEFAULTS`), erlaubte Werte in `EDITABLE`, Beispiel in `config.example.toml`.
- Design: Farben, Formen und allgemeine Bausteine kommen aus [core-ui](https://github.com/Ben-Zoe/core-ui) (Kopie in `web/vendor/core-ui`). Dort ändern und mit `tools/update-core-ui.sh` übernehmen; `web/style.css` und `web/modern.css` enthalten nur, was Inklang selbst braucht. Neue Farben in Seiten über Variablen (`var(--ui-…)` oder die alten Namen wie `var(--ink)`), nicht fest.
- Neue Seiten: Zugriffsregel in `inklang/webapp.py` (`GUEST`, `ADMIN`, sonst Mitglied) und Tab in `web/nav.js`.
- Alles, was Root-Rechte braucht, läuft nur über die Hilfsprogramme `inklang/dnsctl.py` (Positivliste) und `inklang/tsctl.py` (feste Befehle ohne Argumente), nie direkt aus der Webapp. Ändert sich eins davon, ändert sich der Fingerabdruck in `updater.py` und `install.sh` mit.
- Neue Version: `VERSION` und `CHANGELOG.md` anpassen, Release mit Tag `vX.Y.Z` auf GitHub.
