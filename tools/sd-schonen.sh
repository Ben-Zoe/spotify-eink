#!/usr/bin/env bash
# SD-Karte schonen: weniger Schreibzugriffe, ohne dass Verlauf oder Absturz-Protokolle verloren gehen.
# Wird von install.sh (und damit von update.sh) aufgerufen, kann aber auch allein laufen:
#   sudo tools/sd-schonen.sh
# Jeder Schritt prüft erst, ob er schon erledigt ist – mehrfach ausführen schadet nicht.
#
#  1. Auslagerung in den RAM (zram, komprimiert) statt auf die Karte; Swap-Datei auf der Karte aus
#  2. noatime: Lesen schreibt nicht mehr bei jeder Datei die „zuletzt gelesen“-Zeit zurück
#  3. Protokoll (journald) bleibt dauerhaft (für die Absturz-Analyse), schreibt aber seltener und
#     höchstens 30 MB; rsyslog aus, falls vorhanden – es schreibt alles ein zweites Mal nach /var/log
set -uo pipefail
[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"

say() { echo "    $*"; }

# ---------------------------------------------------------------- 1. zram
if swapon --show=NAME --noheadings 2>/dev/null | grep -q zram || systemctl is-enabled --quiet rpi-zram 2>/dev/null; then
  say "zram ist schon aktiv bzw. vom System eingerichtet"
else
  if ! dpkg -s zram-tools >/dev/null 2>&1; then
    apt-get install -y -qq zram-tools >/dev/null 2>&1 || say "zram-tools nicht installierbar – übersprungen"
  fi
  if [ -f /etc/default/zramswap ]; then
    printf 'ALGO=zstd\nPERCENT=50\nPRIORITY=100\n' > /etc/default/zramswap
    systemctl enable --now zramswap >/dev/null 2>&1 && say "zram-Auslagerung aktiv (50 % des RAM, komprimiert)"
  fi
fi
# Swap auf der Karte abschalten, wenn zram läuft
if swapon --show=NAME --noheadings 2>/dev/null | grep -q zram; then
  if systemctl list-unit-files 2>/dev/null | grep -q '^dphys-swapfile'; then
    dphys-swapfile swapoff >/dev/null 2>&1; systemctl disable --now dphys-swapfile >/dev/null 2>&1
    say "Swap-Datei auf der Karte (dphys-swapfile) abgeschaltet"
  fi
  for s in $(swapon --show=NAME --noheadings 2>/dev/null | grep -v zram); do
    swapoff "$s" 2>/dev/null && say "Swap $s abgeschaltet"
    # dauerhaft: Eintrag in /etc/fstab auskommentieren (Sicherung als fstab.inklang-bak)
    if grep -qE "^[^#].*[[:space:]]swap[[:space:]]" /etc/fstab; then
      cp -n /etc/fstab /etc/fstab.inklang-bak
      sed -i -E 's|^([^#].*[[:space:]]swap[[:space:]].*)$|# inklang: zram statt Swap auf der Karte\n#\1|' /etc/fstab
    fi
  done
fi

# ---------------------------------------------------------------- 2. noatime
if findmnt -no OPTIONS / | tr ',' '\n' | grep -qx noatime; then
  say "noatime ist schon gesetzt"
else
  line=$(awk '$1 !~ /^#/ && $2 == "/" {print NR; exit}' /etc/fstab)
  if [ -n "$line" ]; then
    cp -n /etc/fstab /etc/fstab.inklang-bak
    cp /etc/fstab /tmp/fstab.new
    awk -v n="$line" 'NR == n { if ($4 == "defaults") $4 = "defaults,noatime"; else if ($4 !~ /noatime/) $4 = $4 ",noatime" } {print}' \
      OFS='\t' /etc/fstab > /tmp/fstab.new
    errs() { findmnt --verify --tab-file "$1" 2>&1 | grep -c '\[E\]'; }
    if findmnt --verify --tab-file /tmp/fstab.new 2>&1 | grep -q '^0 parse errors' \
       && [ "$(errs /tmp/fstab.new)" -le "$(errs /etc/fstab)" ]; then        # lesbar und nicht schlechter als vorher
      cat /tmp/fstab.new > /etc/fstab
      mount -o remount,noatime / && say "noatime für / gesetzt"
    else
      say "fstab-Prüfung fehlgeschlagen – noatime nicht gesetzt"
    fi
    rm -f /tmp/fstab.new
  else
    mount -o remount,noatime / 2>/dev/null && say "noatime bis zum nächsten Neustart (kein /-Eintrag in fstab)"
  fi
fi

# ---------------------------------------------------------------- 3. Protokolle
mkdir -p /etc/systemd/journald.conf.d /var/log/journal
printf '[Journal]\nStorage=persistent\nSystemMaxUse=30M\nSyncIntervalSec=15m\n' > /etc/systemd/journald.conf.d/90-inklang.conf
systemctl restart systemd-journald 2>/dev/null
say "Protokoll: dauerhaft, max. 30 MB, schreibt nur alle 15 Min (Fehler sofort)"
if systemctl is-enabled --quiet rsyslog 2>/dev/null; then
  systemctl disable --now rsyslog >/dev/null 2>&1 && say "rsyslog abgeschaltet (alles steht schon im Journal)"
fi
exit 0
