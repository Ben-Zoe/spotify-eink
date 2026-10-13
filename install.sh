#!/usr/bin/env bash
# Installiert alles auf einem frischen Raspberry Pi OS Lite. Aufruf: ./install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"

echo "==> Pakete installieren"
sudo apt-get update
sudo apt-get install -y git python3-venv python3-pil python3-spidev python3-gpiozero python3-lgpio python3-flask python3-qrcode python3-cryptography \
  wireless-tools fonts-dejavu-core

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

echo "==> Neustart/Herunterfahren aus der Webapp erlauben"
RULE="$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff"
echo "$RULE" | sudo tee /etc/sudoers.d/spotify-eink >/dev/null
sudo chmod 440 /etc/sudoers.d/spotify-eink
sudo visudo -cf /etc/sudoers.d/spotify-eink >/dev/null || { echo "sudoers-Regel ungültig, entferne sie"; sudo rm -f /etc/sudoers.d/spotify-eink; }

echo "==> Autostart einrichten"
sed "s|__APP_DIR__|$APP_DIR|g; s|__USER__|$USER_NAME|g" "$APP_DIR/spotify-eink.service" \
  | sudo tee /etc/systemd/system/spotify-eink.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable spotify-eink.service

cat <<EOF

Fertig. Nächste Schritte:
  1. nano $APP_DIR/config.toml           -> client_id / client_secret eintragen
  2. $APP_DIR/.venv/bin/python $APP_DIR/auth.py   -> einmal bei Spotify einloggen
  3. $APP_DIR/.venv/bin/python $APP_DIR/main.py --demo music   -> Display-Test
  4. sudo systemctl start spotify-eink   (startet ab jetzt auch bei jedem Boot)
     Logs: journalctl -u spotify-eink -f
  5. Webapp: http://$(hostname).local:8080
  6. Optional, Pi als Lautsprecher: $APP_DIR/setup_connect.sh "Spotify Display"
EOF
