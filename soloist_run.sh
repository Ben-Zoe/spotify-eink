#!/usr/bin/env bash
# Startet Spotify Soloist als Lautsprecher "Inklang" (aufgerufen vom Benutzerdienst inklang-soloist).
# Einstellungen und API-Key liegen in ~/.config/inklang/soloist.env (nur für dich lesbar).
set -uo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="$HOME/.local/lib/inklang/soloist/soloist"
: "${SOLOIST_API_KEY:?SOLOIST_API_KEY fehlt – setup_connect.sh erneut ausführen}"

[ -x "$BIN" ] || "$APP_DIR/soloist_update.sh" --no-restart || exit 1

args=(--device-name "${INKLANG_DEVICE_NAME:-Inklang}" --api-key "$SOLOIST_API_KEY"
      --ws "127.0.0.1:${INKLANG_SOLOIST_PORT:-47123}" --initial-volume "${INKLANG_INITIAL_VOLUME:-60}")
# Zwischenspeicher in MB (Standard 300). 0 = Soloist ohne eigenen Zwischenspeicher starten (zum Eingrenzen von Fehlern)
cache="${INKLANG_SOLOIST_CACHE:-300}"
[ "$cache" != 0 ] && args+=(--cache-size "$cache")
# Weitere Soloist-Optionen zum Testen, z. B. mehr Protokoll (welche es gibt: soloist --help)
if [ -n "${INKLANG_SOLOIST_EXTRA:-}" ]; then
  read -r -a extra <<< "$INKLANG_SOLOIST_EXTRA"
  args+=("${extra[@]}")
  echo "Zusätzliche Optionen: $INKLANG_SOLOIST_EXTRA"
fi

# Ausgabe: Equalizer (falls eingerichtet, er leitet zur Soundkarte weiter), sonst die eingestellte
# Soundkarte, sonst die erste USB-Soundkarte, sonst Standardausgabe
sink=""
if systemctl --user -q is-enabled inklang-eq.service 2>/dev/null && command -v pactl >/dev/null; then
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    pactl list short sinks 2>/dev/null | awk '{print $2}' | grep -qx inklang_eq && { sink=inklang_eq; break; }
    sleep 1
  done
  [ -n "$sink" ] || echo "Equalizer-Ausgabe fehlt, spiele direkt auf die Soundkarte."
fi
[ -n "$sink" ] || sink="${INKLANG_SINK:-}"
if [ -z "$sink" ] && command -v pactl >/dev/null; then
  for _ in 1 2 3 4 5; do        # PipeWire braucht nach dem Booten manchmal ein paar Sekunden
    sink="$(pactl list short sinks 2>/dev/null | awk '$2 ~ /usb/ {print $2; exit}')"
    [ -n "$sink" ] && break
    sleep 2
  done
fi
if [ -n "$sink" ]; then
  args+=(--pipewire-device "$sink")
  echo "Ausgabe: $sink"
else
  echo "Keine USB-Soundkarte gefunden, nutze die Standardausgabe."
fi

"$BIN" "${args[@]}"
rc=$?
if [ "$rc" = 10 ]; then          # Version abgelaufen -> neue holen und gleich weiter
  echo "Soloist-Version abgelaufen, hole die neue …"
  "$APP_DIR/soloist_update.sh" --no-restart --force && exec "$BIN" "${args[@]}"
fi
exit "$rc"
