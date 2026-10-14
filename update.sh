#!/usr/bin/env bash
# Neueste Version holen und neu starten. Einstellungen, Verlauf und Spotify-Anmeldung bleiben erhalten.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

echo "==> Neueste Version holen"
git pull --ff-only

echo "==> Python-Pakete aktualisieren"
"$APP_DIR/.venv/bin/pip" install --upgrade -q -r requirements.txt

echo "==> Dienst, Rechte und DNS-Helfer aktualisieren"
./install.sh --system

echo "==> Neu starten"
sudo systemctl restart spotify-eink
sleep 3
systemctl is-active --quiet spotify-eink && echo "Läuft. Protokoll: journalctl -u spotify-eink -f" \
  || { echo "Start fehlgeschlagen:"; journalctl -u spotify-eink -n 30 --no-pager; exit 1; }
