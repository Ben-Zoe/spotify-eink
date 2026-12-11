#!/usr/bin/env bash
# Installiert alles auf einem frischen Raspberry Pi OS Lite oder einem anderen Debian-basierten
# Einplatinenrechner (z. B. Radxa OS). Aufruf: ./install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
SYSTEM_ONLY=0
[ "${1:-}" = "--system" ] && SYSTEM_ONLY=1      # von update.sh: nur Dienst, Rechte und DNS-Helfer erneuern
IS_PI=0
{ command -v raspi-config >/dev/null || grep -qa "Raspberry Pi" /proc/device-tree/model 2>/dev/null; } && IS_PI=1

install_system() {
  echo "==> Hilfsprogramme für DNS, Tailscale und System-Updates installieren"
  sudo install -D -m 755 -o root -g root "$APP_DIR/inklang/dnsctl.py" /usr/local/lib/spotify-eink/dnsctl.py
  sudo install -D -m 755 -o root -g root "$APP_DIR/inklang/tsctl.py" /usr/local/lib/spotify-eink/tsctl.py
  sudo install -D -m 755 -o root -g root "$APP_DIR/inklang/osctl.py" /usr/local/lib/spotify-eink/osctl.py

  echo "==> Rechte für Neustart, Herunterfahren, DNS, Tailscale-Einrichtung und System-Updates"
  RULE="$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/bin/python3 /usr/local/lib/spotify-eink/dnsctl.py *, /usr/bin/python3 /usr/local/lib/spotify-eink/tsctl.py install, /usr/bin/python3 /usr/local/lib/spotify-eink/tsctl.py setup, /usr/bin/python3 /usr/local/lib/spotify-eink/tsctl.py status, /usr/bin/python3 /usr/local/lib/spotify-eink/osctl.py check, /usr/bin/python3 /usr/local/lib/spotify-eink/osctl.py upgrade"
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
# Inklang WLAN-Wächter (alle 30 Sekunden per Timer). Antwortet der Router nicht, Schritt für Schritt
# nach Dauer des Ausfalls: WLAN neu verbinden (ab 30 s) -> Netzwerkdienst neu starten (ab 1,5 Min)
# -> WLAN-Treiber neu laden (ab 3 Min), danach im Wechsel weiter. Neustart des Pi nur, wenn der
# WLAN-Chip verschwunden ist oder das Netz in Reichweite ist und trotzdem 30 Min nichts geht
# (höchstens alle 6 Stunden). Protokoll für die System-Seite: /var/lib/inklang/netwatch.log
LOG=/var/lib/inklang/netwatch.log
STATE=/run/inklang-netwatch          # "seit wann weg" und "welcher Schritt zuletzt"
note() {
  echo "$(date +%s)|$1|$2" >> "$LOG"; logger -t inklang-netwatch "$2"
  tail -n 120 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; chmod 644 "$LOG"
}
online() {
  local gw; gw=$(ip -4 route show default 2>/dev/null | awk '{print $3; exit}')
  # 3 Versuche: bei schwachem WLAN geht schon mal ein einzelnes Paket verloren
  [ -n "$gw" ] && ping -c3 -i0.3 -W2 "$gw" >/dev/null 2>&1 && return 0
  [ "$(nmcli -t -f CONNECTIVITY general 2>/dev/null)" = "full" ]
}
dur() { local s=$1; [ "$s" -lt 90 ] && echo "${s} s" || echo "$(( (s + 30) / 60 )) Min"; }
now=$(date +%s)
{ read -r since step < "$STATE"; } 2>/dev/null || { since=0; step=0; }
WMOD_FILE=/var/lib/inklang/wlan-module   # Treiber des WLAN-Chips (brcmfmac beim Pi, je nach Board anders)
m=$(basename "$(readlink -f /sys/class/net/wlan0/device/driver/module 2>/dev/null)" 2>/dev/null)
[ -n "$m" ] && [ "$m" != "." ] && [ "$m" != "module" ] && [ "$(cat "$WMOD_FILE" 2>/dev/null)" != "$m" ] && echo "$m" > "$WMOD_FILE"
WMOD=$(cat "$WMOD_FILE" 2>/dev/null); WMOD=${WMOD:-brcmfmac}
if online; then
  [ "${since:-0}" -gt 0 ] && note ok "Netz wieder da (war etwa $(dur $((now - since))) weg)"
  echo "0 0" > "$STATE"; exit 0
fi
if [ "${since:-0}" = 0 ]; then
  since=$now; step=0; note lost "Router nicht erreichbar"
fi
gone=$((now - since))
up=$(cut -d. -f1 /proc/uptime)
if [ ! -e /sys/class/net/wlan0 ] && [ "$up" -gt 600 ] && [ -e "/sys/module/$WMOD" ]; then
  note reboot "WLAN-Chip verschwunden (Treiber abgestürzt), starte den Pi neu"; echo "0 0" > "$STATE"; systemctl reboot; exit 0
fi
# Fahrplan: Sekunden seit dem Ausfall -> Schritt (jeder höchstens einmal), danach alle 5 Min im Wechsel
plan=(30:retry 90:restart 180:driver 300:retry 450:restart 600:driver)
next=""; idx=0
for p in "${plan[@]}"; do
  idx=$((idx + 1)); t=${p%%:*}
  if [ "$gone" -ge "$t" ] && [ "$step" -lt "$idx" ]; then next=${p##*:}; step=$idx; fi
done
if [ -z "$next" ] && [ "$gone" -ge 900 ]; then
  k=$(( (gone - 600) / 300 + ${#plan[@]} ))
  if [ "$step" -lt "$k" ]; then step=$k; [ $((k % 2)) = 0 ] && next=retry || next=restart; fi
fi
echo "$since $step" > "$STATE"
case "$next" in
  retry)   note retry "WLAN neu verbinden"; nmcli radio wifi off; sleep 3; nmcli radio wifi on ;;
  restart) note restart "Netzwerkdienst neu starten"; systemctl restart NetworkManager ;;
  driver)  note driver "WLAN-Treiber neu laden ($WMOD)"; [ "$WMOD" = brcmfmac ] && modprobe -r brcmfmac_wcc 2>/dev/null
           modprobe -r "$WMOD"; sleep 2; modprobe "$WMOD" ;;
esac
if [ "$gone" -ge 1800 ] && [ "$up" -gt 21600 ] && [ $(( (gone / 30) % 60 )) = 0 ]; then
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
  printf '[Unit]\nDescription=Inklang WLAN-Wächter alle 30 Sekunden\n\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=30s\nAccuracySec=5s\n\n[Install]\nWantedBy=timers.target\n' \
    | sudo tee /etc/systemd/system/inklang-netwatch.timer >/dev/null

  if [ -e /dev/watchdog ] || [ -e /dev/watchdog0 ]; then
    echo "==> Hardware-Watchdog: startet den Rechner neu, falls er komplett hängt"
    sudo mkdir -p /etc/systemd/system.conf.d
    printf '[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=2min\n' \
      | sudo tee /etc/systemd/system.conf.d/90-inklang-watchdog.conf >/dev/null
  else
    echo "==> Kein Hardware-Watchdog gefunden, übersprungen"
  fi

  echo "==> SD-Karte schonen: Auslagerung im RAM (zram), noatime, Protokoll dauerhaft aber sparsam"
  sudo bash "$APP_DIR/tools/sd-schonen.sh" || echo "    SD-Karte schonen: nicht alles geklappt (siehe oben)"
  sudo usermod -aG systemd-journal "$USER_NAME" 2>/dev/null || true     # Inklang darf das Protokoll lesen

  echo "==> Autostart einrichten"
  sed "s|__APP_DIR__|$APP_DIR|g; s|__USER__|$USER_NAME|g" "$APP_DIR/spotify-eink.service" \
    | sudo tee /etc/systemd/system/spotify-eink.service >/dev/null
  sudo systemctl daemon-reexec        # übernimmt auch den Hardware-Watchdog
  sudo systemctl daemon-reload
  sudo systemctl enable spotify-eink.service
  sudo systemctl enable inklang-netwatch.timer
  sudo systemctl restart inklang-netwatch.timer      # neuer Takt sofort

  # Fingerabdruck der root-Teile: daran erkennt die Webapp, ob nach einem Update
  # per Knopf noch einmal ./update.sh nötig ist (Berechnung identisch in updater.py)
  cat "$APP_DIR/inklang/dnsctl.py" "$APP_DIR/inklang/tsctl.py" "$APP_DIR/inklang/osctl.py" "$APP_DIR/tools/sd-schonen.sh" \
      "$APP_DIR/spotify-eink.service" <(sed -n '/^install_system()/,/^}/p' "$APP_DIR/install.sh") \
    | sha256sum | cut -d' ' -f1 | sudo tee /usr/local/lib/spotify-eink/system.stamp >/dev/null
}

if [ "$SYSTEM_ONLY" = 1 ]; then
  install_system
  exit 0
fi

echo "==> Pakete installieren"
sudo apt-get update
sudo apt-get install -y git python3-venv python3-pil python3-flask python3-qrcode python3-cryptography \
  wireless-tools iw fonts-dejavu-core dnsmasq python3-numpy
# Display-Ansteuerung: beim Pi gpiozero/lgpio, sonst libgpiod; was es nicht gibt, wird übersprungen
if [ "$IS_PI" = 1 ]; then DISPLAY_PKGS="python3-spidev python3-gpiozero python3-lgpio"; else DISPLAY_PKGS="python3-spidev python3-libgpiod"; fi
for pkg in $DISPLAY_PKGS; do
  sudo apt-get install -y -qq "$pkg" >/dev/null 2>&1 || echo "    $pkg nicht verfügbar, übersprungen"
done
# dnsmasq erst starten, wenn der DNS-Server in der Webapp eingeschaltet wird
if [ ! -f /etc/dnsmasq.d/spotify-eink.conf ]; then
  sudo systemctl disable --now dnsmasq 2>/dev/null || true
fi

echo "==> SPI aktivieren"
if command -v raspi-config >/dev/null; then
  sudo raspi-config nonint do_spi 0
elif ls /dev/spidev* >/dev/null 2>&1; then
  echo "    SPI ist an ($(ls /dev/spidev* | tr '\n' ' '))"
else
  echo "    SPI ist aus. Bei Radxa-Boards: sudo rsetup -> Overlays -> Manage overlays -> spidev auf SPI1 ankreuzen, neu starten"
fi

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

if [ ! -f "$APP_DIR/config.toml" ]; then
  cp "$APP_DIR/config.example.toml" "$APP_DIR/config.toml"
  # Die Waveshare-Treiber sind für den Pi gebaut: anderswo erst ohne Display starten
  [ "$IS_PI" = 1 ] || sed -i 's/^model = .*/model = "none"            # anderes Board: Display-Treiber folgt, bis dahin ohne/' "$APP_DIR/config.toml"
fi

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
