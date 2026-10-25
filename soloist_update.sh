#!/usr/bin/env bash
# Holt die aktuelle Spotify-Soloist-Version direkt von Spotify (ohne root).
# Spotify lässt jede Soloist-Version nach 90 Tagen ablaufen – der Timer ruft das wöchentlich auf.
#   ./soloist_update.sh               neue Version installieren, falls vorhanden, und Dienst neu starten
#   ./soloist_update.sh --no-restart  nur installieren (vom Startskript benutzt)
#   ./soloist_update.sh --force       immer neu installieren
set -euo pipefail

DEST="$HOME/.local/lib/inklang/soloist"
RESTART=1; FORCE=0
for a in "$@"; do
  case "$a" in
    --no-restart) RESTART=0 ;;
    --force) FORCE=1 ;;
  esac
done

case "$(uname -m)" in
  aarch64|arm64) ARCH=arm64 ;;
  armv7l)        ARCH=arm32 ;;
  x86_64)        ARCH=x86_64 ;;
  *) echo "Soloist gibt es für $(uname -m) nicht (nur ARMv7, ARM64, x86_64)." >&2; exit 1 ;;
esac
URL="${SOLOIST_URL:-https://soloist-builds.spotifycdn.com/soloist_release_${ARCH}.tar.gz}"   # SOLOIST_URL nur für Tests

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
curl --fail --location --silent --show-error --retry 3 -o "$tmp/soloist.tar.gz" "$URL"
tar -xzf "$tmp/soloist.tar.gz" -C "$tmp"
if [ ! -x "$tmp/soloist" ]; then
  echo "Im Download fehlt die Datei 'soloist' – Spotify hat das Paket geändert?" >&2
  exit 1
fi

new="$("$tmp/soloist" --version 2>/dev/null | head -1 || true)"
old="$("$DEST/soloist" --version 2>/dev/null | head -1 || true)"
if [ "$FORCE" = 1 ] || [ "$new" != "$old" ]; then
  install -D -m 755 "$tmp/soloist" "$DEST/soloist"
  echo "Soloist installiert: ${new:-?} (vorher: ${old:-keine})"
  if [ "$RESTART" = 1 ] && systemctl --user is-active --quiet inklang-soloist.service 2>/dev/null; then
    systemctl --user restart inklang-soloist.service
    echo "Soloist neu gestartet."
  fi
else
  echo "Soloist ist aktuell: ${old}"
fi
