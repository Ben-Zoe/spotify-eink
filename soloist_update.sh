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
# Abbrüche mitten im Download (z. B. „unexpected eof“, „HTTP/2 stream … PROTOCOL_ERROR“, WLAN-Aussetzer)
# kommen vor: bis zu 5 Versuche. HTTP/1.1, weil HTTP/2-Abbrüche über manche WLAN-Treiber/Router häufiger sind.
# Erst weitermachen, wo abgebrochen wurde; ist das Ergebnis kein gültiges Archiv, von vorne laden.
ok=0
for try in 1 2 3 4 5; do
  if curl --fail --location --silent --show-error --http1.1 --connect-timeout 15 --speed-limit 1024 --speed-time 30 \
          --continue-at - -o "$tmp/soloist.tar.gz" "$URL"; then
    if tar -tzf "$tmp/soloist.tar.gz" >/dev/null 2>&1; then
      ok=1; break
    fi
    echo "Download beschädigt (Versuch $try von 5), lade von vorne …" >&2
    rm -f "$tmp/soloist.tar.gz"
  else
    echo "Download abgebrochen (Versuch $try von 5), versuche es gleich noch einmal …" >&2
    [ "$try" -ge 2 ] && rm -f "$tmp/soloist.tar.gz"        # Weitermachen klappt nicht: von vorne
  fi
  sleep $((try * 3))
done
if [ "$ok" != 1 ]; then
  echo "Soloist konnte nicht heruntergeladen werden. Die installierte Version läuft weiter; später erneut versuchen." >&2
  exit 1
fi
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
