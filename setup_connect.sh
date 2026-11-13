#!/usr/bin/env bash
# Macht den Pi zum Spotify-Connect-Lautsprecher mit Spotify Soloist (offizieller Spotify-Client für Linux).
# Aufruf: ./setup_connect.sh ["Name in der Spotify-App"]   (Standard: Inklang)
#         ./setup_connect.sh --new-key                       API-Key neu eingeben
#
# Was passiert:
#   1. raspotify entfernen, falls vorhanden (librespot spielt bei neueren Spotify-Konten nicht mehr)
#   2. PipeWire als Tonsystem installieren (braucht Soloist)
#   3. Soloist direkt von Spotify laden und als Dienst einrichten – läuft ohne root unter deinem Benutzer
#   4. Wöchentliche Prüfung auf neue Soloist-Versionen (Spotify lässt jede Version nach 90 Tagen ablaufen)
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
NAME="Inklang"; NEW_KEY=0
for a in "$@"; do
  case "$a" in
    --new-key) NEW_KEY=1 ;;
    -*) echo "Unbekannte Option: $a" >&2; exit 1 ;;
    *) NAME="$a" ;;
  esac
done
ENV_DIR="$HOME/.config/inklang"
ENV_FILE="$ENV_DIR/soloist.env"
UNIT_DIR="$HOME/.config/systemd/user"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

case "$(uname -m)" in
  aarch64|armv7l|x86_64) ;;
  *) echo "Soloist läuft nur auf ARMv7, ARM64 und x86_64 – dieser Pi ist $(uname -m)." >&2; exit 1 ;;
esac

if dpkg -s raspotify >/dev/null 2>&1; then
  echo "==> raspotify entfernen"
  sudo systemctl disable --now raspotify >/dev/null 2>&1 || true
  sudo apt-get purge -y raspotify
  sudo rm -f /etc/apt/sources.list.d/raspotify.list /usr/share/keyrings/raspotify_key.asc
fi

echo "==> PipeWire installieren"
sudo apt-get update -qq
sudo apt-get install -y -qq pipewire pipewire-pulse wireplumber pulseaudio-utils curl
# Benutzerdienste auch ohne angemeldete SSH-Sitzung laufen lassen (nach dem Booten)
sudo loginctl enable-linger "$USER"
for _ in $(seq 1 10); do [ -d "$XDG_RUNTIME_DIR" ] && break; sleep 1; done
systemctl --user daemon-reload
systemctl --user enable --now pipewire.socket pipewire-pulse.socket wireplumber.service >/dev/null 2>&1 || \
  systemctl --user enable --now pipewire.service pipewire-pulse.service wireplumber.service

echo "==> API-Key"
mkdir -p "$ENV_DIR"; chmod 700 "$ENV_DIR"
if [ "$NEW_KEY" = 1 ] || ! grep -qs '^SOLOIST_API_KEY=.\+' "$ENV_FILE"; then
  echo "    Den Key gibt es unter developer.spotify.com → Dashboard → Spotify Soloist API Key."
  read -rsp "    Soloist-API-Key einfügen (wird nicht angezeigt): " KEY; echo
  KEY="$(printf '%s' "$KEY" | tr -d '[:space:]')"
  [ -n "$KEY" ] || { echo "Kein Key eingegeben." >&2; exit 1; }
else
  KEY="$(sed -n 's/^SOLOIST_API_KEY=//p' "$ENV_FILE")"
  echo "    vorhandenen Key behalten (neu eingeben: ./setup_connect.sh --new-key)"
fi
umask 077
cat > "$ENV_FILE" <<EOF
# Von setup_connect.sh geschrieben. Der Key ist geheim – nicht weitergeben.
SOLOIST_API_KEY=$KEY
INKLANG_DEVICE_NAME=$NAME
INKLANG_SOLOIST_PORT=47123
INKLANG_INITIAL_VOLUME=60
# Bestimmte Ausgabe erzwingen (Name aus: pactl list short sinks), leer = erste USB-Soundkarte
INKLANG_SINK=
# Zwischenspeicher in MB, 0 = aus (nur zum Eingrenzen von Fehlern)
INKLANG_SOLOIST_CACHE=300
# Weitere Soloist-Optionen, z. B. für mehr Protokoll (siehe: ~/.local/lib/inklang/soloist/soloist --help)
INKLANG_SOLOIST_EXTRA=
EOF
chmod 600 "$ENV_FILE"
umask 022

echo "==> Soloist laden"
chmod +x "$APP_DIR/soloist_run.sh" "$APP_DIR/soloist_update.sh"
"$APP_DIR/soloist_update.sh" --no-restart

echo "==> Dienst einrichten"
mkdir -p "$UNIT_DIR"
cat > "$UNIT_DIR/inklang-soloist.service" <<EOF
[Unit]
Description=Inklang Spotify-Lautsprecher (Spotify Soloist)
After=pipewire.service pipewire-pulse.service wireplumber.service inklang-eq.service network-online.target
Wants=pipewire.service pipewire-pulse.service wireplumber.service inklang-eq.service

[Service]
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/soloist_run.sh
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
cat > "$UNIT_DIR/inklang-soloist-update.service" <<EOF
[Unit]
Description=Inklang: neue Spotify-Soloist-Version holen

[Service]
Type=oneshot
ExecStart=$APP_DIR/soloist_update.sh
EOF
cat > "$UNIT_DIR/inklang-soloist-update.timer" <<EOF
[Unit]
Description=Inklang: wöchentlich nach neuer Soloist-Version sehen

[Timer]
OnCalendar=weekly
RandomizedDelaySec=3h
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now inklang-soloist-update.timer >/dev/null
systemctl --user enable inklang-soloist.service >/dev/null

echo "==> Equalizer einrichten (in der Webapp unter System → Equalizer, anfangs aus)"
if [ -x "$APP_DIR/.venv/bin/python" ]; then
  (cd "$APP_DIR" && .venv/bin/python -m inklang.eq install) || echo "    Equalizer übersprungen – später in der Webapp einrichten."
else
  echo "    übersprungen (erst install.sh ausführen) – später in der Webapp einrichten."
fi
systemctl --user restart inklang-soloist.service

sleep 5
if systemctl --user is-active --quiet inklang-soloist.service; then
  sink="$(pactl list short sinks 2>/dev/null | awk '$2 ~ /usb/ {print $2; exit}')"
  # PipeWire startet neue Ausgaben oft sehr leise – einmal auf 100 % (WirePlumber merkt sich das).
  # Geregelt wird danach in Spotify bzw. am Verstärker/DAC.
  if [ -n "$sink" ]; then pactl set-sink-volume "$sink" 100% 2>/dev/null || true; fi
  cat <<EOF

Fertig. "$NAME" ist jetzt ein Spotify-Connect-Lautsprecher (Spotify Soloist).
  Ausgabe: ${sink:-Standardausgabe (keine USB-Soundkarte gefunden)}
  1. Spotify-App am Handy öffnen (gleiches WLAN) -> Geräte-Symbol -> "$NAME" wählen und abspielen.
  2. Zu leise? PipeWire steht auf 100 %; lauter in der Spotify-App oder am Verstärker/DAC.
     Prüfen: wpctl get-volume @DEFAULT_AUDIO_SINK@   (1.00 = 100 %)
  Protokoll: journalctl --user -u inklang-soloist -f
EOF
else
  echo "Soloist läuft nicht – Protokoll:" >&2
  journalctl --user -u inklang-soloist -n 30 --no-pager >&2 || true
  exit 1
fi
