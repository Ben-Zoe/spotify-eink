# Inklang

![Inklang – Spotify auf E-Ink, mit Webapp und eigenem Lautsprecher](docs/bilder/inklang-banner.jpg)

**Spotify auf E-Ink.** Ein Raspberry Pi Zero 2 W mit einem Waveshare-4.2"-Display zeigt, was gerade läuft. Dazu kommt eine Webapp fürs Handy als Fernbedienung, Bühne und Statistik. Auf Wunsch wird der Pi selbst zum Spotify-Lautsprecher.

**Version 1.0.0-beta.2** · [Installation](docs/INSTALLATION.md) · [Alle Funktionen](docs/FUNKTIONEN.md) · [Änderungen](CHANGELOG.md) · [Mitmachen](CONTRIBUTING.md)

## Was Inklang kann

- **Display:** Song oder Podcast mit Cover, Fortschritt und den nächsten Titeln. Ohne Musik Uhr, Wochen-Rückblick, Nachtmodus oder ein eigenes Bild.
- **Webapp:** Steuerung wie in der Spotify-App mit Lautsprecher-Wechsel, Suche, eigenen und automatischen Playlists.
- **Zwei Stile:** Papier (schlicht wie das E-Ink-Display) oder Modern (Glas und Farbverläufe), jeweils hell, dunkel oder automatisch. Jeder Benutzer wählt selbst.
- **Layouts:** sechs Vorlagen fürs Display (Klassisch, Großes Cover, Nur Text, Minimal, Cover-Vollbild, Uhr + Song) und ein Baukasten für eigene Layouts mit Live-Vorschau.
- **Bühne:** Vollbild-Visualisierung des laufenden Songs in sechs Darstellungen (Ring, Röhren, Balken, Säulen, Welle, Linie) mit frei wählbarer Farbe. Live zur Musik, wenn der Pi selbst spielt.
- **Verlauf, Statistik, Rückblick:** jede Wiedergabe gespeichert. Hörzeit, Vorhersage für den Tag, Genres, Top-Songs, Geräte, Serien und ein Rückblick als teilbares Bild.
- **Neu:** neue Alben deiner Künstler, neue Podcast-Folgen. Discover Weekly und Release Radar werden jede Woche gesichert.
- **Pi als Lautsprecher:** offizieller Spotify-Client (Soloist) mit USB-Soundkarte und 10-Band-Equalizer.
- **Rund um den Pi:**
  - Updates per Knopf
  - NAS-Backup mit Wake on LAN
  - DNS-Werbeblocker
  - HTTPS mit echtem Zertifikat
  - Fernzugriff von unterwegs über Tailscale, per Knopf ein- und ausschaltbar
  - Benutzer mit Rollen
  - Wachhund und WLAN-Wächter, die einen hängenden Pi selbst wieder hochholen

## So sieht es aus

**Das Display**

![Display: Musik, Podcast, Cover](docs/bilder/display-musik.png)
![Display: Sleep, Wochen-Rückblick, Nachtmodus](docs/bilder/display-leerlauf.png)

**Die Webapp**, hier im Stil Modern dunkel (es gibt auch Modern hell und Papier hell und dunkel):

| Jetzt | Statistik |
|---|---|
| ![Jetzt-Seite mit Live-Bild des Displays und Steuerung](docs/bilder/webapp-jetzt.jpg) | ![Statistik mit Hörzeit pro Monat](docs/bilder/webapp-statistik.jpg) |
| **Neu** | **Layout-Baukasten** |
| ![Neue Releases deiner Künstler](docs/bilder/webapp-neu.jpg) | ![Baukasten für das Display-Layout](docs/bilder/webapp-layout.jpg) |
| **Rückblick** | **Musik** |
| ![Jahres-Rückblick](docs/bilder/webapp-rueckblick.jpg) | ![Suche und automatische Playlists](docs/bilder/webapp-musik.jpg) |

**Die Bühne**, Vollbild-Visualisierung zum laufenden Song:

| Ring | Welle | Röhren |
|---|---|---|
| ![Bühne Ring](docs/bilder/buehne-ring.jpg) | ![Bühne Welle](docs/bilder/buehne-welle.jpg) | ![Bühne Röhren](docs/bilder/buehne-roehren.jpg) |

## Loslegen

Einkaufsliste, Spotify-Zugangsdaten und jeder Schritt stehen in der **[Installationsanleitung](docs/INSTALLATION.md)**. Kurzfassung für Raspberry Pi OS Lite (64-bit):

```bash
git clone git@github.com:Ben-Zoe/spotify-eink.git ~/spotify-eink
cd ~/spotify-eink && ./install.sh
nano config.toml                 # Spotify Client ID + Secret
.venv/bin/python auth.py         # einmal bei Spotify anmelden
sudo systemctl start spotify-eink
./setup_connect.sh               # optional: Pi als Lautsprecher
```

Danach die Webapp öffnen: **http://inklang.local:8080**. Beim ersten Aufruf legst du ein Admin-Konto an. Updates kommen danach per Knopf unter System → Software.

Ohne Pi zum Ausprobieren: `python main.py --fake` startet eine Demo mit simuliertem Spotify unter http://localhost:8080.

## Gut zu wissen

- **Spotify-Konto:** Premium ist nötig, dazu eine eigene App im [Spotify-Developer-Dashboard](https://developer.spotify.com/dashboard). Die App läuft im Development Mode mit Tageskontingent, Inklang fragt deshalb sparsam an. Spielt der Pi selbst, braucht es gar keine Anfragen.
- **Nur fürs Heimnetz gedacht:** Die Webapp nicht per Portfreigabe ins Internet stellen. HTTPS funktioniert auch ohne offenen Port.
- **Deine Daten bleiben auf dem Pi:** Verlauf und Einstellungen liegen dort. Für Genres gehen nur Künstlernamen an Apple Music und Deezer, das lässt sich abschalten.
- **Hilfe:** Die häufigsten Probleme und ihre Lösung stehen am Ende der [Installationsanleitung](docs/INSTALLATION.md#16-wenn-etwas-nicht-klappt). Das Protokoll findest du in der Webapp unter System → Protokoll.

## Mitwirkende

| | Wer | Beitrag |
|---|---|---|
| <img src="https://github.com/Ben-Zoe.png" width="40" alt=""> | [**Ben-Zoe**](https://github.com/Ben-Zoe) | Idee, Anforderungen, Hardware, Tests |
| <img src="https://github.com/anthropics.png" width="40" alt=""> | **Claude** (Anthropic) | Code, Design der Webapp, Dokumentation |

Beiträge sind willkommen, siehe [CONTRIBUTING.md](CONTRIBUTING.md).
