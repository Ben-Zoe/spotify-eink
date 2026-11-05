#!/usr/bin/env bash
# Installiert alles auf einem frischen Raspberry Pi OS Lite. Aufruf: ./install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
SYSTEM_ONLY=0
[ "${1:-}" = "--system" ] && SYSTEM_ONLY=1      # von update.sh: nur Dienst, Rechte und DNS-Helfer erneuern

install_system() {
  echo "==> Hilfsprogramme für DNS und Tailscale installieren"
  sudo install -D -m 755 -o root -g root "$APP_DIR/inklang/dnsctl.py" /usr/local/lib/spotify-eink/dnsctl.py
  sudo install -D -m 755 -o root -g root "$APP_DIR/inklang/tsctl.py" /usr/local/lib/spotify-eink/tsctl.py

  echo "==> Rechte für Neustart, Herunterfahren, DNS und Tailscale-Einrichtung"
  RULE="$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/bin/python3 /usr/local/lib/spotify-eink/dnsctl.py *, /usr/bin/python3 /usr/local/lib/spotify-eink/tsctl.py install, /usr/bin/python3 /usr/local/lib/spotify-eink/tsctl.py setup, /usr/bin/python3 /usr/local/lib/spotify-eink/tsctl.py status"
  echo "$RULE" | sudo tee /etc/sudoers.d/spotify-eink >/dev/null
  sudo chmod 440 /etc/sudoers.d/spotify-eink
  sudo visudo -cf /etc/sudoers.d/spotify-eink >/dev/null || { echo "sudoers-Regel ungültig, entferne sie"; sudo rm -f /etc/sudoers.d/spotify-eink; }

  echo "==> WLAN-Stromsparmodus aus (sonst fällt der Pi Zero 2 W gern aus dem Netz)"
  if [ -d /etc/NetworkManager/conf.d ]; then
    printf '[connection]\nwifi.powersave = 2\n' | sudo tee /etc/NetworkManager/conf.d/90-spotify-eink-wifi.conf >/dev/null
  fi
  command -v iw >/dev/null && sudo iw dev wlan0 set power_save off 2>/dev/null || true

  echo "==> numpy für die Live-Anzeige der Bühne"
  python3 -c "import numpy" 2>/dev/null || sudo apt-get install -y -qq python3-numpy >/dev/null || echo "    numpy nicht installiert – die Bühne zeigt dann nur Muster"

  echo "==> WLAN-Wächter: holt das WLAN zurück, wenn der Router nicht mehr antwortet"
  sudo install -d -m 755 /var/lib/inklang
  sudo tee /usr/local/lib/spotify-eink/netwatch.sh >/dev/null <<'NETWATCH'
#!/bin/bash
# Inklang WLAN-Wächter (alle 2 Minuten per Timer). Antwortet der Router nicht, Schritt für Schritt:
# WLAN neu verbinden -> Netzwerkdienst neu starten -> WLAN-Treiber neu laden. Neustart des Pi nur,
# wenn der WLAN-Chip verschwunden ist oder das Netz in Reichweite ist und trotzdem nichts geht
# (höchstens alle 6 Stunden). Protokoll für die System-Seite: /var/lib/inklang/netwatch.log
LOG=/var/lib/inklang/netwatch.log
STATE=/run/inklang-netwatch
note() {
  echo "$(date +%s)|$1|$2" >> "$LOG"; logger -t inklang-netwatch "$2"
  tail -n 80 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; chmod 644 "$LOG"
}
online() {
  local gw; gw=$(ip -4 route show default 2>/dev/null | awk '{print $3; exit}')
  [ -n "$gw" ] && ping -c1 -W3 "$gw" >/dev/null 2>&1 && return 0
  [ "$(nmcli -t -f CONNECTIVITY general 2>/dev/null)" = "full" ]
}
n=$(cat "$STATE" 2>/dev/null || echo 0)
if online; then
  [ "$n" -gt 0 ] && note ok "Netz wieder da (war etwa $((n * 2)) Min weg)"
  echo 0 > "$STATE"; exit 0
fi
n=$((n + 1)); echo "$n" > "$STATE"
[ "$n" = 1 ] && note lost "Router nicht erreichbar"
up=$(cut -d. -f1 /proc/uptime)
if [ ! -e /sys/class/net/wlan0 ] && [ "$up" -gt 600 ] && [ -e /sys/module/brcmfmac ]; then
  note reboot "WLAN-Chip verschwunden (Treiber abgestürzt), starte den Pi neu"; systemctl reboot; exit 0
fi
case "$n" in
  2|6|12|20|30|45) note retry "WLAN neu verbinden"; nmcli radio wifi off; sleep 4; nmcli radio wifi on ;;
  4|9|16|25) note restart "Netzwerkdienst neu starten"; systemctl restart NetworkManager ;;
  8|35) note driver "WLAN-Treiber neu laden"; modprobe -r brcmfmac_wcc 2>/dev/null; modprobe -r brcmfmac; sleep 2; modprobe brcmfmac ;;
esac
if [ "$n" -ge 15 ] && [ $((n % 15)) = 0 ] && [ "$up" -gt 21600 ]; then
  con=$(nmcli -t -f NAME,TYPE connection show | awk -F: '$2=="802-11-wireless" {print $1; exit}')
  ssid=$(nmcli -g 802-11-wireless.ssid connection show "$con" 2>/dev/null)
  if [ -n "$ssid" ] && nmcli -t -f SSID device wifi list --rescan yes 2>/dev/null | grep -qxF "$ssid"; then
    note reboot "WLAN „$ssid“ in Reichweite, aber keine Verbindung: starte den Pi neu"; systemctl reboot
  fi
fi
exit 0
NETWATCH
  sudo chmod 755 /usr/local/lib/spotify-eink/netwatch.sh
  printf '[Unit]\nDescription=Inklang WLAN-Wächter\n\n[Service]\nType=oneshot\nExecStart=/usr/local/lib/spotify-eink/netwatch.sh\n' \
    | sudo tee /etc/systemd/system/inklang-netwatch.service >/dev/null
  printf '[Unit]\nDescription=Inklang WLAN-Wächter alle 2 Minuten\n\n[Timer]\nOnBootSec=3min\nOnUnitActiveSec=2min\nAccuracySec=15s\n\n[Install]\nWantedBy=timers.target\n' \
    | sudo tee /etc/systemd/system/inklang-netwatch.timer >/dev/null

  echo "==> Hardware-Watchdog: startet den Pi neu, falls er komplett hängt"
  sudo mkdir -p /etc/systemd/system.conf.d
  printf '[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=2min\n' \
    | sudo tee /etc/systemd/system.conf.d/90-inklang-watchdog.conf >/dev/null

  echo "==> Protokoll dauerhaft speichern (max. 50 MB), damit sich Abstürze nachvollziehen lassen"
  sudo mkdir -p /etc/systemd/journald.conf.d /var/log/journal
  printf '[Journal]\nStorage=persistent\nSystemMaxUse=50M\n' | sudo tee /etc/systemd/journald.conf.d/90-inklang.conf >/dev/null
  sudo systemctl restart systemd-journald || true
  sudo usermod -aG systemd-journal "$USER_NAME" 2>/dev/null || true     # Inklang darf das Protokoll lesen

  echo "==> Autostart einrichten"
  sed "s|__APP_DIR__|$APP_DIR|g; s|__USER__|$USER_NAME|g" "$APP_DIR/spotify-eink.service" \
    | sudo tee /etc/systemd/system/spotify-eink.service >/dev/null
  sudo systemctl daemon-reexec        # übernimmt auch den Hardware-Watchdog
  sudo systemctl daemon-reload
  sudo systemctl enable spotify-eink.service
  sudo systemctl enable --now inklang-netwatch.timer

  # Fingerabdruck der root-Teile: daran erkennt die Webapp, ob nach einem Update
  # per Knopf noch einmal ./update.sh nötig ist (Berechnung identisch in updater.py)
  cat "$APP_DIR/inklang/dnsctl.py" "$APP_DIR/inklang/tsctl.py" "$APP_DIR/spotify-eink.service" <(sed -n '/^install_system()/,/^}/p' "$APP_DIR/install.sh") \
    | sha256sum | cut -d' ' -f1 | sudo tee /usr/local/lib/spotify-eink/system.stamp >/dev/null
}

if [ "$SYSTEM_ONLY" = 1 ]; then
  install_system
  exit 0
fi

echo "==> Pakete installieren"
sudo apt-get update
sudo apt-get install -y git python3-venv python3-pil python3-spidev python3-gpiozero python3-lgpio python3-flask python3-qrcode python3-cryptography \
  wireless-tools fonts-dejavu-core dnsmasq python3-numpy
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
