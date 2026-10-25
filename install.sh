#!/usr/bin/env bash
# Installiert alles auf einem frischen Raspberry Pi OS Lite. Aufruf: ./install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
SYSTEM_ONLY=0
[ "${1:-}" = "--system" ] && SYSTEM_ONLY=1      # von update.sh: nur Dienst, Rechte und DNS-Helfer erneuern

install_system() {
  echo "==> DNS-Hilfsprogramm installieren"
  sudo install -D -m 755 -o root -g root "$APP_DIR/dnsctl.py" /usr/local/lib/spotify-eink/dnsctl.py

  echo "==> Rechte für Neustart, Herunterfahren und DNS"
  RULE="$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/bin/python3 /usr/local/lib/spotify-eink/dnsctl.py *"
  echo "$RULE" | sudo tee /etc/sudoers.d/spotify-eink >/dev/null
  sudo chmod 440 /etc/sudoers.d/spotify-eink
  sudo visudo -cf /etc/sudoers.d/spotify-eink >/dev/null || { echo "sudoers-Regel ungültig, entferne sie"; sudo rm -f /etc/sudoers.d/spotify-eink; }

  echo "==> WLAN-Stromsparmodus aus (sonst fällt der Pi Zero 2 W gern aus dem Netz)"
  if [ -d /etc/NetworkManager/conf.d ]; then
    printf '[connection]\nwifi.powersave = 2\n' | sudo tee /etc/NetworkManager/conf.d/90-spotify-eink-wifi.conf >/dev/null
  fi
  command -v iw >/dev/null && sudo iw dev wlan0 set power_save off 2>/dev/null || true

  echo "==> Autostart einrichten"
  sed "s|__APP_DIR__|$APP_DIR|g; s|__USER__|$USER_NAME|g" "$APP_DIR/spotify-eink.service" \
    | sudo tee /etc/systemd/system/spotify-eink.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable spotify-eink.service

  # Fingerabdruck der root-Teile: daran erkennt die Webapp, ob nach einem Update
  # per Knopf noch einmal ./update.sh nötig ist (Berechnung identisch in updater.py)
  cat "$APP_DIR/dnsctl.py" "$APP_DIR/spotify-eink.service" <(sed -n '/^install_system()/,/^}/p' "$APP_DIR/install.sh") \
    | sha256sum | cut -d' ' -f1 | sudo tee /usr/local/lib/spotify-eink/system.stamp >/dev/null
}

if [ "$SYSTEM_ONLY" = 1 ]; then
  install_system
  exit 0
fi

echo "==> Pakete installieren"
sudo apt-get update
sudo apt-get install -y git python3-venv python3-pil python3-spidev python3-gpiozero python3-lgpio python3-flask python3-qrcode python3-cryptography \
  wireless-tools fonts-dejavu-core dnsmasq
# dnsmasq erst starten, wenn der DNS-Server in der Webapp eingeschaltet wird
if [ ! -f /etc/dnsmasq.d/spotify-eink.conf ]; then
  sudo systemctl disable --now dnsmasq 2>/dev/null || true
fi

echo "==> SPI aktivieren"
sudo raspi-config nonint do_spi 0

echo "==> Waveshare-Treiber holen"
if [ ! -d "$APP_DIR/lib/waveshare_epd" ]; then
  tmp="$(mktemp -d)"
  git clone --depth 1 --filter=blob:none --sparse https://github.com/waveshare/e-Paper "$tmp/e-Paper"
  git -C "$tmp/e-Paper" sparse-checkout set RaspberryPi_JetsonNano/python/lib
  mkdir -p "$APP_DIR/lib"
  cp -r "$tmp/e-Paper/RaspberryPi_JetsonNano/python/lib/waveshare_epd" "$APP_DIR/lib/"
  rm -rf "$tmp"
fi

echo "==> Python-Umgebung"
python3 -m venv --system-site-packages "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade -r "$APP_DIR/requirements.txt"

[ -f "$APP_DIR/config.toml" ] || cp "$APP_DIR/config.example.toml" "$APP_DIR/config.toml"

install_system

cat <<EOF

Fertig. Nächste Schritte:
  1. nano $APP_DIR/config.toml           -> client_id / client_secret eintragen
  2. $APP_DIR/.venv/bin/python $APP_DIR/auth.py   -> einmal bei Spotify einloggen
  3. $APP_DIR/.venv/bin/python $APP_DIR/main.py --demo music   -> Display-Test
  4. sudo systemctl start spotify-eink   (startet ab jetzt auch bei jedem Boot)
     Logs: journalctl -u spotify-eink -f
  5. Webapp: http://$(hostname).local:8080  -> beim ersten Öffnen Admin-Konto anlegen
  6. Optional, Pi als Lautsprecher: $APP_DIR/setup_connect.sh   (fragt nach dem Soloist-API-Key)
EOF
