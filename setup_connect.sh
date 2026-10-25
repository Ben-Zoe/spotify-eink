#!/usr/bin/env bash
# Macht den Pi zum Spotify-Connect-Lautsprecher (raspotify/librespot) mit USB-Soundkarte.
# Aufruf: ./setup_connect.sh ["Name in der Spotify-App"]
# Braucht Pi Zero 2 W (oder neuer) – der alte Pi Zero W wird von raspotify nicht unterstützt.
set -euo pipefail

NAME="${1:-Inklang}"
CONF=/etc/raspotify/conf

if [ "$(uname -m)" = "armv6l" ]; then
  echo "Dieser Pi ist ARMv6 (Pi Zero W 1. Generation) – raspotify läuft hier nicht." >&2
  exit 1
fi

echo "==> raspotify installieren"
if ! dpkg -s raspotify >/dev/null 2>&1; then
  sudo apt-get install -y curl
  curl -sL https://dtcooper.github.io/raspotify/install.sh | sh
fi
# raspotify macht /etc/raspotify nur für root lesbar (chmod 600) – darum mit sudo prüfen
sudo test -f "$CONF" || { echo "$CONF fehlt – raspotify-Installation prüfen." >&2; exit 1; }

echo "==> USB-Soundkarte suchen"
CARD="$(awk -F'[][]' '/USB-Audio/ {gsub(/ /, "", $2); print $2; exit}' /proc/asound/cards || true)"
if [ -n "$CARD" ]; then
  DEVICE_LINE="LIBRESPOT_DEVICE=\"plughw:CARD=$CARD,DEV=0\""
  echo "    gefunden: $CARD"
else
  # Ohne Soundkarte stumm laufen lassen: so bleibt der Pi als Gerät nutzbar (z. B. für das
  # Sichern von Discover Weekly / Release Radar), ohne an einer fehlenden Tonausgabe zu scheitern.
  DEVICE_LINE=$'LIBRESPOT_BACKEND="pipe"\nLIBRESPOT_DEVICE="/dev/null"'
  echo "    Keine USB-Soundkarte gefunden – \"$NAME\" läuft vorerst stumm."
  echo "    Das reicht fürs Sichern von Discover Weekly und Release Radar."
  echo "    Für Ton: Soundkarte über den OTG-Adapter an die Buchse USB stecken und dieses Skript erneut ausführen."
fi

echo "==> Konfiguration schreiben"
# Anmeldung speichern, damit der Pi nach Neustarts in der Webapp-Geräteliste bleibt
sudo sed -i 's/^\s*LIBRESPOT_DISABLE_CREDENTIAL_CACHE=/# LIBRESPOT_DISABLE_CREDENTIAL_CACHE=/' "$CONF"
# Alten Block von uns entfernen, neuen anhängen (spätere Werte gewinnen)
sudo sed -i '/^# >>> spotify-eink/,/^# <<< spotify-eink/d' "$CONF"
sudo tee -a "$CONF" >/dev/null <<EOF
# >>> spotify-eink
LIBRESPOT_NAME="$NAME"
LIBRESPOT_BITRATE="320"
LIBRESPOT_DEVICE_TYPE="speaker"
LIBRESPOT_INITIAL_VOLUME="60"
$DEVICE_LINE
# <<< spotify-eink
EOF

sudo systemctl enable raspotify >/dev/null
sudo systemctl restart raspotify
sleep 2
if systemctl is-active --quiet raspotify; then
  cat <<EOF

Fertig. "$NAME" ist jetzt ein Spotify-Connect-Lautsprecher.
  1. Spotify-App am Handy öffnen (gleiches WLAN) -> Geräte-Symbol -> "$NAME" wählen.
     Ab dann ist die Anmeldung gespeichert und das Gerät erscheint auch in der Webapp.
  2. Kein Ton? Lautstärke prüfen:  alsamixer -c ${CARD:-0}
  Logs: journalctl -u raspotify -f
EOF
else
  echo "raspotify läuft nicht – siehe: journalctl -u raspotify -n 50" >&2
  exit 1
fi
