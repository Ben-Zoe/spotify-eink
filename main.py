#!/usr/bin/env python3
"""Inklang starten (Display + Webapp). Der Code liegt im Ordner inklang/.

  python main.py                         # normaler Betrieb (so startet ihn auch systemd)
  python main.py --fake --preview x.png  # ohne Spotify-Konto: simulierte Wiedergabe
  python main.py --demo music            # Demo-Bild aufs Display (Verkabelung testen)
"""
from inklang.main import main

if __name__ == "__main__":
    main()
