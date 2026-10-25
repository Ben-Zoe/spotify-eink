# Installation

Diese Anleitung führt dich von der leeren SD-Karte bis zum laufenden Display. Rechne mit etwa einer Stunde.

**Inhalt**

1. [Was du brauchst](#1-was-du-brauchst)
2. [Spotify-Zugangsdaten besorgen](#2-spotify-zugangsdaten-besorgen)
3. [Betriebssystem auf die SD-Karte](#3-betriebssystem-auf-die-sd-karte)
4. [Display anschließen](#4-display-anschließen)
5. [Code auf den Pi holen](#5-code-auf-den-pi-holen)
6. [Installieren und einrichten](#6-installieren-und-einrichten)
7. [Bei Spotify anmelden](#7-bei-spotify-anmelden)
8. [Starten und testen](#8-starten-und-testen)
9. [Optional: Pi als Spotify-Lautsprecher](#9-optional-pi-als-spotify-lautsprecher)
10. [Optional: Backup aufs NAS](#10-optional-backup-aufs-nas)
10c. [Optional: HTTPS mit echtem Zertifikat](#10c-optional-https-mit-echtem-zertifikat)
11. [Updates einspielen](#11-updates-einspielen)
12. [Wenn etwas nicht klappt](#12-wenn-etwas-nicht-klappt)

---

## 1. Was du brauchst

### Hardware

| Teil | Hinweis |
|---|---|
| **Raspberry Pi Zero 2 WH** | „WH“ = mit fertig gelöteter Stiftleiste. Beim Zero 2 **W** ohne H musst du die 40-polige Leiste selbst einlöten. Ein alter Pi Zero W (1. Generation) reicht fürs Display, aber nicht für den Spotify-Lautsprecher. |
| **Waveshare 4.2" e-Paper, Version 2** | Als HAT (wird aufgesteckt) oder als Modul mit Kabel. Schwarz/weiß. Die V2 erkennst du am Aufdruck „V2“ auf der Rückseite. |
| **microSD-Karte**, 16–32 GB | Markenkarte mit „A1“ oder „A2“, z. B. SanDisk oder Samsung. |
| **Netzteil 5 V, 2,5 A**, Micro-USB | Das offizielle Raspberry-Pi-Netzteil ist ideal. Schwache Handy-Netzteile führen zu Abstürzen (die System-Seite warnt dann vor Unterspannung). |
| Optional: **USB-Soundkarte** + **Micro-USB-OTG-Adapter** + Aktivlautsprecher | Nur nötig, wenn der Pi selbst Musik abspielen soll (Abschnitt 9). |
| Optional: **NAS** | Für automatische Backups (Abschnitt 10). |

### Konten und Zugänge

- **Spotify Premium.** Spotify verlangt seit Februar 2026 für eigene Developer-Apps ein aktives Premium-Abo des App-Besitzers. Läuft es aus, hört die App auf zu funktionieren.
- **WLAN-Name und -Passwort.**
- Ein PC oder Mac mit SD-Kartenleser für die Einrichtung.

---

## 2. Spotify-Zugangsdaten besorgen

Das Display braucht eine eigene, kostenlose „App“ bei Spotify. Daraus bekommst du zwei Werte: **Client ID** und **Client Secret**.

1. Öffne <https://developer.spotify.com/dashboard> und melde dich mit deinem **Spotify-Premium-Konto** an.
2. Beim ersten Mal: Nutzungsbedingungen akzeptieren und ggf. die E-Mail-Adresse bestätigen.
3. Klicke auf **Create app** und fülle aus:

   | Feld | Eintrag |
   |---|---|
   | App name | `Inklang` (frei wählbar, aber ohne „Spotify“ im Namen – das verbieten Spotifys Regeln) |
   | App description | `E-Ink-Anzeige im Wohnzimmer` (frei wählbar) |
   | Website | leer lassen |
   | **Redirect URIs** | `http://127.0.0.1:8888/callback` eintragen und auf **Add** klicken |
   | Which API/SDKs are you planning to use? | **Web API** anhaken |

   Die Redirect URI muss **exakt** so lauten. Spotify erlaubt dort kein `localhost` mehr, nur `127.0.0.1`.
4. Nutzungsbedingungen anhaken, **Save**.
5. Öffne die neue App → **Settings**. Dort stehen:
   - **Client ID**: direkt sichtbar, kopieren.
   - **Client Secret**: auf **View client secret** klicken, kopieren.

Beide Werte trägst du in Schritt 6 in `config.toml` ein.

> **Geheim halten:** Das Client Secret ist wie ein Passwort. `config.toml` steht deshalb in `.gitignore` und landet nie im Repository.

**Weitere Personen im Haushalt:** Im „Development Mode“ dürfen höchstens 5 Spotify-Konten die App nutzen. Weitere Konten trägst du in der App unter **User Management** ein. Für dich selbst als Besitzer ist das nicht nötig.

---

## 3. Betriebssystem auf die SD-Karte

1. Installiere den **Raspberry Pi Imager**: <https://www.raspberrypi.com/software/>
2. Wähle:
   - **Gerät:** Raspberry Pi Zero 2 W
   - **Betriebssystem:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)** (ohne Desktop). Beim alten Pi Zero W die 32-bit-Variante.
   - **Speicher:** deine SD-Karte
3. Im Schritt zur **Anpassung** (je nach Imager-Version „Einstellungen bearbeiten“ oder ein eigener Assistenten-Schritt) ausfüllen:
   - **Hostname:** `eink` (dann heißt die Webapp später `http://eink.local:8080`)
   - **Benutzername und Passwort** festlegen (z. B. `pi`)
   - **WLAN:** Name, Passwort, Land `DE`
   - **Zeitzone:** `Europe/Berlin`, Tastatur `de`
   - **SSH aktivieren** (Anmeldung mit Passwort)
4. Schreiben, Karte in den Pi, Strom anschließen. Der erste Start dauert 2–3 Minuten.
5. Vom PC aus verbinden (Windows: PowerShell, Mac/Linux: Terminal):

   ```bash
   ssh pi@eink.local
   ```

   Klappt `eink.local` nicht, schau im Router nach der IP-Adresse des Pi und nimm die: `ssh pi@192.168.178.xx`.

**Tipp:** Vergib dem Pi im Router eine **feste IP-Adresse**. Dann bleibt der QR-Code auf dem Display immer gültig.

---

## 4. Display anschließen

Pi vorher vom Strom trennen.

**HAT-Version:** einfach auf die Stiftleiste stecken, Display zeigt vom Pi weg.

**Modul mit Kabel:** so verbinden:

| Display | Pi-Pin (physisch) | Funktion |
|---|---|---|
| VCC | 1 | 3,3 V |
| GND | 6 | Masse |
| DIN | 19 | GPIO10 (MOSI) |
| CLK | 23 | GPIO11 (SCLK) |
| CS | 24 | GPIO8 (CE0) |
| DC | 22 | GPIO25 |
| RST | 11 | GPIO17 |
| BUSY | 18 | GPIO24 |
| PWR (nur neuere Platinen) | 12 | GPIO18 |

---

## 5. Code auf den Pi holen

Das Repository ist privat, der Pi braucht deshalb einmalig eine Leseberechtigung. Am einfachsten und sichersten ist ein **Deploy Key**: ein Schlüssel, der nur dieses eine Repository lesen darf.

Auf dem Pi:

```bash
sudo apt-get update && sudo apt-get install -y git
ssh-keygen -t ed25519 -C "spotify-eink-pi" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

Die ausgegebene Zeile (beginnt mit `ssh-ed25519`) kopieren. Dann auf GitHub:

1. Dein Repository öffnen → **Settings** → **Deploy keys** → **Add deploy key**
2. Titel: `Raspberry Pi`, Schlüssel einfügen, **Allow write access** **nicht** anhaken → **Add key**

Wieder auf dem Pi:

```bash
git clone git@github.com:Ben-Zoe/spotify-eink.git ~/spotify-eink
```

Die Frage nach dem Fingerabdruck von github.com mit `yes` beantworten.

---

## 6. Installieren und einrichten

```bash
cd ~/spotify-eink
./install.sh
```

Das Skript installiert alle Pakete, schaltet die Display-Schnittstelle (SPI) ein, lädt den Waveshare-Treiber, richtet den Autostart ein und legt `config.toml` an. Dauer auf dem Zero 2 W: etwa 10 Minuten.

Danach die Spotify-Daten eintragen:

```bash
nano config.toml
```

```toml
[spotify]
client_id = "hier die Client ID"
client_secret = "hier das Client Secret"
```

Speichern mit `Strg+O`, `Enter`, beenden mit `Strg+X`. Alle anderen Einstellungen kannst du später bequem in der Webapp unter **System** ändern.

---

## 7. Bei Spotify anmelden

```bash
.venv/bin/python auth.py
```

1. Das Skript zeigt einen langen Link. Öffne ihn am Handy oder PC und melde dich bei Spotify an.
2. Bestätige die Berechtigungen.
3. Der Browser landet auf einer Seite `http://127.0.0.1:8888/callback?code=…`, die **nicht lädt**. Das ist richtig so.
4. Kopiere die **komplette Adresse** aus der Adresszeile und füge sie im Terminal ein, `Enter`.

Die Anmeldung wird gespeichert und automatisch erneuert, das musst du nur einmal machen.

---

## 8. Starten und testen

```bash
.venv/bin/python main.py --demo music     # Testbild: prüft Kabel und Treiber
sudo systemctl start spotify-eink          # Display starten (läuft ab jetzt auch nach jedem Neustart)
journalctl -u spotify-eink -f              # Live-Protokoll, beenden mit Strg+C
```

Spiel jetzt irgendwo Musik auf deinem Spotify-Konto ab. Nach spätestens 15 Sekunden erscheint der Titel auf dem Display.

**Webapp:** am Handy `http://eink.local:8080` öffnen (oder den QR-Code auf dem Sleep-Bildschirm scannen) und über „Zum Startbildschirm hinzufügen“ wie eine App ablegen.

**Erstes Öffnen:** Die Webapp fragt nach einem Namen und Passwort für das **Admin-Konto**. Lege es gleich an, bevor jemand anderes im WLAN die Seite öffnet. Weitere Personen fügst du unter **System → Benutzer** als „Mitglied“ oder „Gast“ hinzu.

---

## 9. Optional: Pi als Spotify-Lautsprecher

USB-Soundkarte über den OTG-Adapter an die mittlere Buchse **„USB“** stecken (nicht „PWR“), Lautsprecher anschließen, dann:

```bash
./setup_connect.sh "Inklang"
```

Anschließend in der Spotify-App am Handy einmal das Gerät **Inklang** auswählen. Ab dann taucht es auch in der Webapp auf. Dieser Lautsprecher wird auch für das automatische Sichern von Discover Weekly und Release Radar gebraucht.

---

## 10. Optional: Backup aufs NAS

In der Webapp unter **System → Backup**:

1. NAS-Adresse (am besten die IP), Freigabe (z. B. `backup`), Benutzer und Passwort eintragen.
2. **Verbindung testen**, dann **Jetzt sichern**.
3. „Einmal im Monat sichern“ einschalten.

Funktioniert mit Synology, QNAP, Fritz!Box-NAS und Windows-Freigaben (SMB 2/3). Der NAS-Benutzer braucht Schreibrechte auf die Freigabe.

**NAS schläft?** „NAS vorher aufwecken“ einschalten. Der Pi schickt dann vor jedem Backup (und beim Verbindungstest) ein Wake-on-LAN-Signal und wartet, bis die Freigabe erreichbar ist. Dafür:

1. Am NAS Wake on LAN einschalten – Synology: Systemsteuerung → Hardware & Energie → „WOL auf LAN 1 aktivieren“; QNAP: Systemsteuerung → Hardware → Allgemein → „Wake on LAN“.
2. MAC-Adresse eintragen: solange das NAS wach ist, findet **Ermitteln** sie selbst. Sonst steht sie in der Fritz!Box unter Heimnetz → Netzwerk beim NAS.
3. Mit **NAS aufwecken** testen, während das NAS schläft.

Das NAS muss per Kabel am Router hängen – über WLAN wachen die meisten nicht auf. Wieder einschlafen lässt es sein eigener Energiesparplan.

**Wiederherstellen:** Jedes Backup-ZIP enthält eine `WIEDERHERSTELLEN.txt` mit den drei nötigen Befehlen.

---

## 10b. Optional: Pi als DNS-Server fürs Heimnetz

In der Webapp unter **System → DNS** einschalten, Werbeblocker-Liste wählen, speichern. Danach den Pi im Router als DNS-Server eintragen. Die Seite zeigt die genauen Schritte für die Fritz!Box (Variante A: ausfallsicher, Variante B: Statistik pro Gerät). Voraussetzung: Der Pi hat im Router eine feste IP-Adresse (siehe Tipp in Abschnitt 3).

## 10c. Optional: HTTPS mit echtem Zertifikat

1. Bei [deSEC](https://desec.io) registrieren, unter **Domain Management** mit **+** eine Adresse anlegen (z. B. `ben-eink.dedyn.io`), unter **Token Management** einen Token erzeugen und kopieren.
2. Webapp → **System → HTTPS**: Anbieter, Adresse und Token eintragen, **Speichern**, **Zertifikat holen** (1–3 Minuten).
3. **HTTPS verwenden** einschalten und die Webapp ab jetzt über `https://ben-eink.dedyn.io` öffnen.

Ist der Pi **nicht** dein DNS-Server, in der Fritz!Box unter Heimnetz → Netzwerk → Netzwerkeinstellungen → **DNS-Rebind-Schutz** die Adresse als Ausnahme eintragen. Es wird kein Port im Router geöffnet.

## 11. Updates einspielen

**Per Knopf (empfohlen):** Webapp → **System** → **Software & Gerät**. Der Pi schaut alle 6 Stunden nach einer neuen Version; ist eine da, erscheint ein Punkt am Zahnrad. „Was ist neu?“ zeigt die Änderungen, **Jetzt aktualisieren** installiert sie und startet die App neu (etwa 20 Sekunden). Schlägt etwas fehl, bleibt automatisch die bisherige Version. Mit **Vorherige Version wiederherstellen** geht es jederzeit einen Schritt zurück.

Der Knopf arbeitet ohne root-Rechte. Ändert ein Update Systemteile (DNS-Helfer, Dienst-Datei, Rechte), sagt die Seite Bescheid – dann einmal per SSH:

```bash
cd ~/spotify-eink
./update.sh
```

`update.sh` holt die neueste Version, aktualisiert Python-Pakete, Dienst und DNS-Hilfsprogramm und startet das Display neu.

**Eine bestimmte Version** (z. B. die Beta) statt der neuesten:

```bash
git fetch --tags && git checkout v1.0.0-beta.1 && ./install.sh --system && sudo systemctl restart spotify-eink
``` Deine Einstellungen, der Verlauf und die Spotify-Anmeldung bleiben erhalten, weil sie nicht im Repository liegen.

---

## 12. Wenn etwas nicht klappt

| Problem | Lösung |
|---|---|
| Display bleibt weiß, Protokoll hängt bei „busy“ | Kabel BUSY/RST prüfen; Display-Version in `config.toml` (`model = "epd4in2_V2"` bzw. `"epd4in2"` für V1) |
| `ssh: Could not resolve hostname eink.local` | IP-Adresse aus dem Router nehmen |
| `git clone`: „Permission denied (publickey)“ | Deploy Key aus Schritt 5 fehlt oder falsch kopiert |
| `auth.py`: „INVALID_CLIENT“ | Client ID/Secret in `config.toml` prüfen (keine Leerzeichen, Anführungszeichen stehen lassen) |
| `auth.py`: „INVALID_CLIENT: Invalid redirect URI“ | Redirect URI im Spotify-Dashboard muss exakt `http://127.0.0.1:8888/callback` sein |
| „403“ oder „user may not be registered“ | Das Konto, mit dem du dich anmeldest, muss der App-Besitzer sein oder unter **User Management** stehen; Premium nötig |
| Webapp meldet „Fehlende Berechtigung“ | `rm .spotify_cache` und `auth.py` erneut ausführen |
| Pi startet neu oder hängt | Netzteil prüfen, System-Seite zeigt Unterspannung an |
| Admin-Passwort vergessen | `.venv/bin/python users.py passwd NAME` |
| Nach DNS-Umstellung kein Internet | Im Router zurück auf automatische DNS-Server stellen, dann auf der DNS-Seite die Prüfungen ansehen |

Weitere Hilfe: Protokoll mit `journalctl -u spotify-eink -n 100` ansehen oder in der Webapp unter **System → Protokoll**.
