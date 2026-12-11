# Installation

Diese Anleitung führt dich von der leeren SD-Karte bis zum laufenden Inklang-Display. Rechne mit etwa einer Stunde, plus Wartezeit beim ersten Start.

**Inhalt**

1. [Was du brauchst](#1-was-du-brauchst)
2. [Spotify-Zugangsdaten besorgen](#2-spotify-zugangsdaten-besorgen)
3. [Betriebssystem auf die SD-Karte](#3-betriebssystem-auf-die-sd-karte)
4. [Display anschließen](#4-display-anschließen)
5. [Code auf den Pi holen](#5-code-auf-den-pi-holen)
6. [Installieren und einrichten](#6-installieren-und-einrichten)
7. [Bei Spotify anmelden](#7-bei-spotify-anmelden)
8. [Starten und testen](#8-starten-und-testen)
9. [Optional: Pi als Spotify-Lautsprecher (Soloist)](#9-optional-pi-als-spotify-lautsprecher-soloist)
10. [Optional: Backup aufs NAS (mit Wake on LAN)](#10-optional-backup-aufs-nas-mit-wake-on-lan)
11. [Optional: Pi als DNS-Server fürs Heimnetz](#11-optional-pi-als-dns-server-fürs-heimnetz)
12. [Optional: HTTPS mit echtem Zertifikat](#12-optional-https-mit-echtem-zertifikat)
13. [Optional: Fernzugriff mit Tailscale](#13-optional-fernzugriff-mit-tailscale)
14. [Updates](#14-updates)
15. [Spotify-Limit: was du wissen solltest](#15-spotify-limit-was-du-wissen-solltest)
16. [Wenn etwas nicht klappt](#16-wenn-etwas-nicht-klappt)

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
| Optional: **eigene Domain** (ca. 5 € im Jahr) | Für HTTPS mit echtem Zertifikat (Abschnitt 12). |

### Konten und Zugänge

- **Spotify Premium.** Spotify verlangt seit Februar 2026 für eigene Developer-Apps ein aktives Premium-Abo des App-Besitzers. Läuft es aus, hört die App auf zu funktionieren.
- **WLAN-Name und -Passwort.** Der Pi Zero 2 W kann nur **2,4 GHz**.
- Ein PC oder Mac mit SD-Kartenleser für die Einrichtung.

---

## 2. Spotify-Zugangsdaten besorgen

Inklang braucht eine eigene, kostenlose „App“ bei Spotify. Daraus bekommst du zwei Werte: **Client ID** und **Client Secret**.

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

> **Geheim halten:** Das Client Secret ist wie ein Passwort. `config.toml` steht deshalb in `.gitignore` und landet nie im Repository. Rotierst du das Secret später im Dashboard, trag das neue in `config.toml` ein und starte neu (`sudo systemctl restart spotify-eink`) – `auth.py` musst du dafür nicht wiederholen.

**Weitere Personen im Haushalt:** Im „Development Mode“ dürfen höchstens 5 Spotify-Konten die App nutzen. Weitere Konten trägst du in der App unter **User Management** ein. Für dich selbst als Besitzer ist das nicht nötig.

**Nur eine App pro Konto aktiv nutzen:** Seit Juli 2026 teilen sich alle Apps eines Spotify-Entwicklerkontos ein gemeinsames Tageskontingent an Anfragen (Abschnitt 14). Eine alte Bastel-App, die noch läuft, nimmt Inklang also Kontingent weg.

---

## 3. Betriebssystem auf die SD-Karte

1. Installiere den **Raspberry Pi Imager**: <https://www.raspberrypi.com/software/>
2. Wähle:
   - **Gerät:** Raspberry Pi Zero 2 W
   - **Betriebssystem:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)** (ohne Desktop).
   - **Speicher:** deine SD-Karte
3. Im Schritt zur **Anpassung** (je nach Imager-Version „Einstellungen bearbeiten“ oder ein eigener Assistenten-Schritt) ausfüllen:
   - **Hostname:** `inklang` (dann heißt die Webapp später `http://inklang.local:8080`)
   - **Benutzername und Passwort** festlegen (z. B. `ben`). Das Passwort-Feld beim erneuten Flashen **neu eintippen** – der Imager zeigt sonst das alte (verschlüsselt) an.
   - **WLAN:** Name, Passwort, Land `DE`
   - **Zeitzone:** `Europe/Berlin`, Tastatur `de`
   - **SSH aktivieren** (Anmeldung mit Passwort)
4. Schreiben, Karte in den Pi, Strom anschließen.
5. **Beim ersten Start 10 Minuten warten.** Der Pi übernimmt die Einstellungen, vergrößert die Partition und startet dabei ein- bis zweimal neu. In dieser Zeit taucht er im Router auf und verschwindet wieder – das ist normal.
6. Vom PC aus verbinden (Windows: PowerShell, Mac/Linux: Terminal):

   ```bash
   ssh ben@inklang.local
   ```

   Klappt `inklang.local` nicht, schau im Router nach der IP-Adresse des Pi und nimm die: `ssh ben@192.168.0.xx`. Meldet SSH „Host key changed“ (nach erneutem Flashen), einmal `ssh-keygen -R inklang.local` ausführen.

### Optional: Anmelden ohne Passwort (SSH-Schlüssel)

Mit einem Schlüssel musst du beim Verbinden kein Passwort mehr eintippen. Das ist ein anderer Schlüssel als der in Schritt 5: Dieser hier liegt auf deinem **PC** und öffnet den Pi, der in Schritt 5 liegt auf dem **Pi** und öffnet GitHub.

1. **Schlüssel am PC erzeugen** (PowerShell bzw. Terminal). Speicherort mit Enter bestätigen, Passphrase optional:

   ```bash
   ssh-keygen -t ed25519
   ```

   Hast du schon eine Datei `id_ed25519` in deinem `.ssh`-Ordner, überspring diesen Schritt und nimm die vorhandene.

2. **Öffentlichen Schlüssel auf den Pi kopieren** (fragt ein letztes Mal nach dem Passwort):

   Windows (PowerShell):

   ```powershell
   type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh ben@inklang.local "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
   ```

   Mac/Linux:

   ```bash
   ssh-copy-id ben@inklang.local
   ```

   Wichtig ist das `ssh` vor `ben@…`. Fehlt es, meldet PowerShell „is not recognized as the name of a cmdlet“.

3. **Testen:** `ssh ben@inklang.local` sollte jetzt ohne Passwort klappen.

4. **Kurzname (optional):** Lege die Datei `.ssh/config` in deinem Benutzerordner an (Windows: `C:\Users\<du>\.ssh\config`, ohne Endung):

   ```
   Host inklang
       HostName inklang.local
       User ben
   ```

   Danach reicht `ssh inklang`. Für den Zugriff von unterwegs (Abschnitt 13) trägst du bei `HostName` den Tailscale-Namen ein.

5. **Passwort-Login abschalten (optional):** erst, wenn der Schlüssel sicher funktioniert. Auf dem Pi:

   ```bash
   sudo sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
   sudo systemctl restart ssh
   ```

   Lass dabei die bestehende Verbindung offen und teste in einem zweiten Fenster, ob du noch reinkommst. Sonst sperrst du dich aus und musst die SD-Karte neu flashen.

**Tipp:** Vergib dem Pi im Router eine **feste IP-Adresse** (Fritz!Box: Heimnetz → Netzwerk → Gerät → „Diesem Netzwerkgerät immer die gleiche IPv4-Adresse zuweisen“). Dann bleibt der QR-Code auf dem Display immer gültig, und der DNS-Server (Abschnitt 11) braucht das sowieso.

---

## 4. Display anschließen

Pi vorher vom Strom trennen.

**HAT-Version:** einfach auf die Stiftleiste stecken, Display zeigt vom Pi weg. Hat die Treiberplatine Schalter, steht „Interface Config“ auf **0** (4-Line SPI).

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

Antwortet das Display nicht (lockeres Kabel), bricht Inklang nach 30 Sekunden ab und zeigt in der Webapp „Das E-Ink-Display reagiert nicht“. Webapp und Verlauf laufen trotzdem weiter.

---

## 5. Code auf den Pi holen

Das Repository ist privat, der Pi braucht deshalb einmalig eine Leseberechtigung. Am einfachsten und sichersten ist ein **Deploy Key**: ein Schlüssel, der nur dieses eine Repository lesen darf.

Auf dem Pi:

```bash
sudo apt-get update && sudo apt-get install -y git
ssh-keygen -t ed25519 -C "inklang-pi" -f ~/.ssh/id_ed25519 -N ""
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

> Der Ordner heißt absichtlich weiter `spotify-eink` – Dienst und Pfade hängen daran. Wurde das Repository auf GitHub in `inklang` umbenannt, funktioniert die alte Adresse weiter (GitHub leitet um). Sauberer: `git clone git@github.com:Ben-Zoe/inklang.git ~/spotify-eink`.

---

## 6. Installieren und einrichten

```bash
cd ~/spotify-eink
./install.sh
```

Das Skript installiert alle Pakete, schaltet die Display-Schnittstelle (SPI) ein, lädt den Waveshare-Treiber, schaltet den **WLAN-Stromsparmodus** ab (sonst fällt der Zero 2 W gern aus dem Netz), richtet den Autostart und die Rechte für Neustart/DNS ein und legt `config.toml` an. Dauer auf dem Zero 2 W: etwa 10 Minuten. Fragt es nach einem Neustart, ist das wegen SPI normal.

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

Die Anmeldung wird gespeichert und automatisch erneuert, das musst du nur einmal machen. `auth.py` nicht mit `sudo` starten.

---

## 8. Starten und testen

```bash
.venv/bin/python main.py --demo music     # Testbild: prüft Kabel und Treiber
sudo systemctl start spotify-eink          # Inklang starten (läuft ab jetzt auch nach jedem Neustart)
journalctl -u spotify-eink -f              # Live-Protokoll, beenden mit Strg+C
```

Spiel jetzt irgendwo Musik auf deinem Spotify-Konto ab. Nach spätestens 30 Sekunden erscheint der Titel auf dem Display.

**Webapp:** am Handy `http://inklang.local:8080` öffnen (oder den QR-Code auf dem Sleep-Bildschirm scannen) und über „Zum Startbildschirm hinzufügen“ wie eine App ablegen.

**Erstes Öffnen:** Die Webapp fragt nach einem Namen und Passwort für das **Admin-Konto**. Lege es gleich an, bevor jemand anderes im WLAN die Seite öffnet. Weitere Personen fügst du unter **System → Benutzer** als „Mitglied“ oder „Gast“ hinzu. Nach 30 Minuten ohne Bedienung meldet die Webapp automatisch ab (einstellbar unter System → Einstellungen → Webapp, 0 = nie).

Optional den Gerätenamen auch beim Pi selbst setzen, falls du im Imager etwas anderes gewählt hast:

```bash
sudo hostnamectl set-hostname inklang && sudo reboot
```

---

## 9. Optional: Pi als Spotify-Lautsprecher (Soloist)

Der Pi wird zum Spotify-Connect-Lautsprecher „Inklang“. Dafür nutzt Inklang **Spotify Soloist**, den offiziellen Spotify-Client für den Raspberry Pi (seit August 2026). Der früher übliche raspotify/librespot spielt bei vielen neueren Spotify-Konten nichts mehr ab („error audio key“) – `setup_connect.sh` entfernt ihn automatisch, falls er installiert ist.

**Bonus:** Läuft Musik über den Pi, liest Inklang den Status direkt von Soloist. Songwechsel und Pause erscheinen sofort, und Spotifys Tageskontingent wird geschont.

### Soloist-API-Key holen

1. <https://developer.spotify.com/dashboard> öffnen (mit deinem Premium-Konto).
2. **Spotify Soloist API Key** öffnen, Bedingungen lesen und akzeptieren, **Key erzeugen**.
3. Key kopieren. Er ist geheim und an dein Konto gebunden – nicht weitergeben und nicht in Chats posten.

### Einrichten

USB-Soundkarte über den OTG-Adapter an die mittlere Buchse **„USB“** stecken (nicht „PWR“), Lautsprecher anschließen, dann:

```bash
cd ~/spotify-eink
./setup_connect.sh
```

Das Skript fragt einmal nach dem API-Key (die Eingabe wird nicht angezeigt) und erledigt den Rest:

- installiert **PipeWire** (Tonsystem, das Soloist braucht),
- lädt Soloist direkt von Spotify nach `~/.local/lib/inklang/soloist` und richtet es als Dienst unter deinem Benutzer ein (startet nach jedem Neustart),
- sucht die USB-Soundkarte (ohne Karte: Standardausgabe),
- schaut **wöchentlich nach einer neuen Soloist-Version**. Spotify lässt jede Version nach 90 Tagen ablaufen; ist eine abgelaufen, holt der Pi beim Start sofort die neue.

Danach in der Spotify-App am Handy (gleiches WLAN) unten aufs Geräte-Symbol tippen und **Inklang** wählen. Ab dann taucht es auch in der Webapp unter „Lautsprecher“ auf, und die System-Seite zeigt den Pi-Lautsprecher-Status.

Nützliche Befehle:

```bash
journalctl --user -u inklang-soloist -f      # Protokoll von Soloist
systemctl --user restart inklang-soloist     # neu starten
./setup_connect.sh --new-key                 # neuen API-Key eintragen
./setup_connect.sh "Küche"                   # anderen Namen in der Spotify-App
./soloist_update.sh                          # sofort nach neuer Soloist-Version sehen
wpctl set-volume @DEFAULT_AUDIO_SINK@ 100%   # PipeWire-Lautstärke (richtet setup_connect.sh schon ein)
alsamixer                                    # Regler der Soundkarte, falls sie welche hat (F6 = Karte wählen)
```

### Equalizer

Unter **System → Equalizer** stellst du den Klang des Pi-Lautsprechers ein: 10 Bänder von 31 Hz bis 16 kHz (±12 dB) oder eine Voreinstellung („Mehr Bass“, „Loudness“, „Stimme & Podcast“, „Kleine Lautsprecher“ …). Änderungen sind sofort zu hören. Damit nichts übersteuert, senkt Inklang die Grundlautstärke um so viel, wie die Kurve anhebt – bei kräftigem Bass also etwas lauter am Verstärker oder in Spotify drehen.

Technisch ist das ein kleiner PipeWire-Filter (Benutzerdienst `inklang-eq`) zwischen Soloist und Soundkarte. Ausgeschaltet stehen alle Bänder auf 0 dB, der Klang bleibt dann unverändert. `setup_connect.sh` richtet ihn mit ein; hast du den Lautsprecher schon vorher eingerichtet, einmal auf der Seite **Equalizer einrichten** tippen (Soloist startet dabei kurz neu).

```bash
systemctl --user status inklang-eq           # läuft der Filter?
journalctl --user -u inklang-eq -n 30        # Protokoll
.venv/bin/python -m inklang.eq install        # neu einrichten (z. B. nach Wechsel der Soundkarte)
```

Auf der Seite **Neu** unter „Für dich von Spotify“ → Einrichtung muss als „Name des Pi-Lautsprechers“ derselbe Name stehen (Standard `Inklang`). Den Lautsprecher braucht Inklang auch für das automatische Sichern von Discover Weekly und Release Radar.

---

## 10. Optional: Backup aufs NAS (mit Wake on LAN)

In der Webapp unter **System → Backup**:

1. NAS-Adresse (am besten die IP), Freigabe (z. B. `backup`), Benutzer und Passwort eintragen.
2. **Verbindung testen**, dann **Jetzt sichern**.
3. „Einmal im Monat sichern“ einschalten.

Funktioniert mit Synology, QNAP, Fritz!Box-NAS und Windows-Freigaben (SMB 2/3). Der NAS-Benutzer braucht Schreibrechte auf die Freigabe. Gesichert werden Verlauf, Einstellungen, Benutzer, Spotify-Anmeldung und das HTTPS-Zertifikat.

**NAS schläft?** „NAS vorher aufwecken“ einschalten. Der Pi schickt dann vor jedem Backup (und beim Verbindungstest) ein Wake-on-LAN-Signal und wartet, bis die Freigabe erreichbar ist. Dafür:

1. Am NAS Wake on LAN einschalten – Synology: Systemsteuerung → Hardware & Energie → „WOL auf LAN 1 aktivieren“; QNAP: Systemsteuerung → Hardware → Allgemein → „Wake on LAN“.
2. MAC-Adresse eintragen: solange das NAS wach ist, findet **Ermitteln** sie selbst. Sonst steht sie in der Fritz!Box unter Heimnetz → Netzwerk beim NAS.
3. Mit **NAS aufwecken** testen, während das NAS schläft.

Das NAS muss per Kabel am Router hängen – über WLAN wachen die meisten nicht auf. Wieder einschlafen lässt es sein eigener Energiesparplan.

**Wiederherstellen:** Jedes Backup-ZIP enthält eine `WIEDERHERSTELLEN.txt` mit den drei nötigen Befehlen.

---

## 11. Optional: Pi als DNS-Server fürs Heimnetz

Werbeblocker fürs ganze WLAN, eigene Namen wie `inklang.home` und Statistik pro Gerät.

1. Feste IP für den Pi im Router vergeben (Tipp in Abschnitt 3).
2. Webapp → **System → DNS**: einschalten, Werbeblocker-Liste wählen (HaGeZi Normal ist ein guter Start), speichern.
3. Den Pi im Router als DNS-Server eintragen. Die Seite zeigt die genauen Schritte für die Fritz!Box (Variante A: ausfallsicher, Variante B: Statistik pro Gerät).
4. Testen: am Handy WLAN kurz aus und an, dann eine Seite mit Werbung öffnen. Auf der DNS-Seite tauchen Anfragen und Blockierungen auf.

---

## 12. Optional: HTTPS mit echtem Zertifikat

Verschlüsselte Webapp mit grünem Schloss, ohne Browser-Warnung und **ohne offenen Port im Router**: Der Pi beweist Let's Encrypt über einen kurzen DNS-Eintrag, dass ihm die Adresse gehört.

**Empfohlen: eigene Domain + deSEC** (die kostenlosen `dedyn.io`-Adressen nimmt deSEC seit September 2026 nicht mehr an).

1. Domain kaufen, z. B. eine `.de` bei [INWX](https://www.inwx.de) (ca. 5 € im Jahr).
2. Bei [deSEC](https://desec.io) (kostenlos) unter **Domain Management** mit **+** die Domain eintragen.
3. Bei INWX unter der Domain die **Nameserver** auf `ns1.desec.io` und `ns2.desec.org` umstellen; die DS-Einträge, die deSEC anzeigt, unter **DNSSEC** eintragen. Die Umstellung braucht manchmal ein paar Stunden.
4. Bei deSEC unter **Token Management** einen Token erzeugen.
5. Webapp → **System → HTTPS**: Anbieter **deSEC**, Adresse (z. B. `inklang.deinname.de`) und Token eintragen, **Speichern**, **Zertifikat holen** (1–3 Minuten).
6. **HTTPS verwenden** einschalten und die Webapp ab jetzt über `https://inklang.deinname.de` öffnen. Lesezeichen und Startbildschirm-Symbol umstellen.

Andere Anbieter funktionieren genauso: **dynv6**, **ipv64** (beide kostenlos mit eigener Subdomain), DuckDNS oder **Cloudflare** mit eigener Domain.

Im Heimnetz muss die Adresse auf den Pi zeigen:
- **Pi ist dein DNS-Server** (Abschnitt 11): passiert automatisch.
- **Sonst:** den Schalter „Adresse öffentlich auf den Pi zeigen lassen“ anlassen (deSEC, DuckDNS) bzw. beim Anbieter von Hand die Heimnetz-IP des Pi eintragen, und in der Fritz!Box unter Heimnetz → Netzwerk → Netzwerkeinstellungen → **DNS-Rebind-Schutz** die Adresse als Ausnahme eintragen.

Das Zertifikat erneuert sich etwa 30 Tage vor Ablauf von selbst, ohne Neustart. Über `http://<IP>:8080` kommst du weiterhin rein, falls einmal etwas klemmt.

---

## 13. Optional: Fernzugriff mit Tailscale

Inklang auch unterwegs steuern, ohne Portfreigabe im Router: [Tailscale](https://tailscale.com) verbindet deine Geräte über ein privates Netz. Für private Nutzung kostenlos.

1. Webapp → **System → Fernzugriff** → **Tailscale installieren** (1–3 Minuten, Paket aus der offiziellen Quelle `pkgs.tailscale.com`).
   Bei einer älteren Installation erscheint stattdessen der Hinweis, einmal `./update.sh` per SSH auszuführen – danach geht es per Knopf.
2. **Fernzugriff an** einschalten und **Bei Tailscale anmelden** antippen. Mit demselben Konto anmelden, das du auf Handy oder Laptop nutzt. Die Seite merkt von selbst, wenn es geklappt hat.
3. Auf dem Handy die Tailscale-App installieren, anmelden und verbinden. Inklang ist dann unterwegs unter **http://inklang:8080** erreichbar (oder über die 100.x-Adresse, die die Seite anzeigt).
4. Optional **HTTPS über Tailscale** einschalten: Inklang läuft dann zusätzlich unter `https://inklang.<dein-tailnet>.ts.net` mit gültigem Zertifikat. Beim ersten Mal muss Tailscale das einmal freischalten, die Seite zeigt den Link dazu.

Mit dem Schalter trennst du den Pi vom Tailscale-Netz, er bleibt aber angemeldet und ist mit einem Tipp wieder da. **Pi aus Tailscale abmelden** entfernt ihn ganz; zum Wiederverbinden ist dann eine neue Anmeldung nötig.

Lieber per SSH? Das geht genauso: `curl -fsSL https://tailscale.com/install.sh | sh` und `sudo tailscale up`. Die Fernzugriff-Seite erkennt das und übernimmt.

---

## Anderes Board statt Raspberry Pi (z. B. Radxa Cubie A7Z)

Inklang läuft auch auf anderen ARM-Boards mit Debian, getestet wird gerade der Radxa Cubie A7Z mit Radxa OS (Debian 13). Unterschiede zum Pi:

- **System:** das Image des Herstellers nehmen (beim A7Z das „A733 Unified System Image“, Variante `cli`, auf microSD mit Balena Etcher). Anmeldung beim ersten Start meist `radxa` / `radxa`, sofort mit `passwd` ändern.
- **SPI einschalten:** `sudo rsetup` → *Overlays* → *Manage overlays* → spidev auf SPI1 ankreuzen, neu starten. Danach zeigt `ls /dev/spidev*` z. B. `/dev/spidev1.0`.
- **Hostname ändern:** neben `sudo hostnamectl set-hostname …` auch die Zeile `127.0.1.1` in `/etc/hosts` anpassen, sonst meldet `sudo` „unable to resolve host“.
- **Zeitzone einstellen:** Radxa OS steht ab Werk auf UTC, dann gehen „seit HH:MM“, Nachtruhe und Wochen-Rückblick eine Stunde falsch. `sudo timedatectl set-timezone Europe/Vienna` (bzw. `Europe/Berlin`), danach `sudo systemctl restart spotify-eink`. Prüfen mit `timedatectl`.
- **Installieren:** wie in Abschnitt 5 und 6. `install.sh` erkennt, dass es kein Pi ist, überspringt `raspi-config` und die Pi-Pakete und stellt `display.model = "none"` ein. Inklang läuft dann ohne Display: Webapp, Verlauf, Statistik und Lautsprecher (Abschnitt 9) funktionieren, gezeichnet wird nichts.
- **Display (7,5" HD, 880 × 528):** Waveshare-Treiber-HAT per 9-poligem Kabel an die gleichen Pin-Nummern wie beim Pi: VCC 1 (3,3 V), GND 6, DIN 19, CLK 23, CS 24, DC 22, RST 11, BUSY 18, PWR 12. Am HAT *Display Config* auf **A**, *Interface Config* auf **0**. Mit **B** läuft das HD-Panel zwar, wird aber zu schwach angesteuert: Weiß wirkt grau, Schrift franst aus, alte Bilder scheinen durch (das Panel steht nicht in Waveshares Schaltertabelle, A ist am echten Gerät geprüft). Das Flachbandkabel des Panels hat eine Richtung: bleibt das Display weiß und meldet `tools/epd_test.py --probe`, dass BUSY sich nie bewegt, umgedreht einstecken (nur ohne Strom).
- **Umzug vom alten Gerät:** Auf dem neuen Gerät unter **System → Umzug von einem anderen Inklang** die Adresse des alten (z. B. `inklang.local:8080`) und einen Admin dort eintragen, **Stand übernehmen**. Geholt werden Verlauf, Einstellungen, Benutzer, Layouts, Spotify-Anmeldung, HTTPS-Zertifikat und das eigene Bild; Display-Einstellungen (Modell, Pins, Drehung, Layout) und das Wetter bleiben vom neuen Gerät. Der bisherige Stand des neuen Geräts wird vorher als `cache/vor-umzug-….zip` gesichert, danach startet Inklang neu – anmelden dann mit den Zugangsdaten des alten Geräts. Voraussetzung: beide Geräte auf einer Version mit Umzug (altes Gerät vorher per Knopf aktualisieren). Mit *Altes Gerät danach herunterfahren* zählen nicht beide weiter.
  - Test: `python3 tools/epd_test.py` zeichnet ein Testbild (ein Voll-Refresh dauert etwa 23 s).
  - In `config.toml` unter `[display]` dann `model = "hd7in5b_gpiod"` setzen und Inklang neu starten. Andere Pins: Abschnitt `[display.pins]` in `config.example.toml`.
  - Bis es eigene Ansichten für 880 × 528 gibt, werden die 400 × 300-Ansichten gleichmäßig vergrößert und mittig gezeigt.

## 14. Updates

**Per Knopf (empfohlen):** Webapp → **System** → **Software**. Der Pi schaut alle 6 Stunden nach einer neuen Version; ist eine da, erscheint ein Punkt am Zahnrad. „Was ist neu?“ zeigt die Änderungen, **Jetzt aktualisieren** installiert sie und startet die App neu (etwa 20 Sekunden). Schlägt etwas fehl, bleibt automatisch die bisherige Version. Mit **Vorherige Version wiederherstellen** geht es jederzeit einen Schritt zurück.

Der Knopf arbeitet ohne root-Rechte. Ändert ein Update Systemteile (DNS-Helfer, Dienst-Datei, Rechte), sagt die Seite Bescheid – dann einmal per SSH:

```bash
cd ~/spotify-eink
./update.sh
```

`update.sh` holt die neueste Version, aktualisiert Python-Pakete, Dienst und DNS-Hilfsprogramm und startet Inklang neu.

**Betriebssystem (Pakete):** Ebenfalls unter **System → Software**, Abschnitt *Betriebssystem*. **System-Pakete prüfen** holt die Paketlisten und zeigt, was aktualisiert werden kann. **System aktualisieren und neu starten** macht dasselbe wie per SSH `sudo apt update && sudo apt full-upgrade && sudo apt autoremove` und startet danach neu. Selbst geänderte Konfigurationsdateien bleiben erhalten. Das dauert einige Minuten; Musik und Display sind solange weg, die Seite zeigt den Fortschritt und lädt nach dem Neustart von selbst neu. Schlägt ein Schritt fehl, wird nicht neu gestartet und das Protokoll steht auf der Seite. Der Knopf erscheint nach dem ersten `./update.sh` (er braucht einen kleinen root-Helfer).

**SD-Karte schonen:** `install.sh` bzw. `update.sh` richtet ein, dass weniger auf die Karte geschrieben wird: Auslagerung komprimiert im RAM (zram) statt auf der Karte, `noatime` für das Dateisystem, und das Systemprotokoll schreibt nur noch alle 15 Minuten (Fehler sofort) und höchstens 30 MB. Das Protokoll bleibt über Neustarts erhalten, damit sich Abstürze nachvollziehen lassen. Einzeln ausführen: `sudo tools/sd-schonen.sh`. Vorher gesicherte `/etc/fstab` liegt als `/etc/fstab.inklang-bak` daneben.

**Soloist** aktualisiert sich unabhängig davon wöchentlich selbst (Abschnitt 9).

**Eine bestimmte Version** statt der neuesten:

```bash
git fetch --tags && git checkout v1.0.0-beta.3 && ./install.sh --system && sudo systemctl restart spotify-eink
```

Deine Einstellungen, der Verlauf und die Spotify-Anmeldung bleiben bei allen Updates erhalten, weil sie nicht im Repository liegen.

---

## 15. Spotify-Limit: was du wissen solltest

Spotify gibt eigenen Apps nur ein **Tageskontingent** an Anfragen und nennt keine genauen Zahlen. Ist es aufgebraucht, sperrt Spotify einzelne Funktionen (z. B. „Pause“ oder „Künstler-Alben“) für bis zu 24 Stunden. Inklang geht damit so um:

- **Sparsam abfragen:** beim Abspielen alle 30 Sekunden und zusätzlich genau zum Songende, im Sleep-Modus alle 2 Minuten, nachts alle 5 Minuten. Nur bei offener Webapp alle 10 Sekunden. Spielt der Pi selbst (Soloist), fragt Inklang Spotify gar nicht.
- **Hintergrund gedrosselt:** Neuheiten, Genres und Playlists teilen sich höchstens 20 Anfragen pro Stunde (`background_per_hour` in `config.toml`). Genres kommen von Apple Music und Deezer, nicht von Spotify.
- **Sperre erkannt:** Display und Webapp zeigen „Spotify-Pause – weiter um …“. Gesperrt bleibt nur die betroffene Funktion; Inklang fragt dort alle 10 Minuten einmal vorsichtig nach. Automatische Playlists werden nach der Sperre nachgeholt.
- **Überblick:** Die System-Seite zeigt „Spotify-Anfragen heute“ und gesperrte Funktionen. Im Spotify-Dashboard siehst du unter deiner App die Anfragen pro Tag.

---

## 16. Wenn etwas nicht klappt

| Problem | Lösung |
|---|---|
| Pi verschwindet kurz nach dem ersten Start aus dem Router | Normal: erster Start dauert bis zu 10 Minuten mit Neustarts (Abschnitt 3) |
| Pi fällt immer wieder aus dem WLAN | `install.sh` schaltet den WLAN-Stromsparmodus ab; vorher von Hand: `sudo nmcli connection modify <WLAN-Name> 802-11-wireless.powersave 2`. Netzteil prüfen: `vcgencmd get_throttled` muss `0x0` zeigen |
| `ssh: Could not resolve hostname inklang.local` | IP-Adresse aus dem Router nehmen |
| SSH: „Host key changed“ | Nach erneutem Flashen normal: `ssh-keygen -R inklang.local` |
| PowerShell: „… is not recognized as the name of a cmdlet“ beim Schlüssel-Kopieren | `ssh` vor `ben@…` vergessen, siehe [SSH-Schlüssel](#optional-anmelden-ohne-passwort-ssh-schlüssel) |
| SSH fragt trotz Schlüssel nach dem Passwort | Schlüssel in `~/.ssh/authorized_keys` auf dem Pi prüfen, Rechte: `chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys` |
| Falsches Benutzerpasswort gesetzt | Angemeldet: `passwd`. Sonst neu flashen und das Passwort im Imager neu eintippen |
| 7,5" HD: Bild blass, Weiß grau, Schrift verschwommen, alte Bilder scheinen durch | Am Treiber-HAT *Display Config* auf **A** stellen (nur ohne Strom) |
| Display bleibt weiß, Webapp meldet „Display reagiert nicht“ | Kabel BUSY/RST prüfen; Schalter „Interface Config“ auf 0; `ls /dev/spidev*` muss etwas zeigen, sonst `sudo raspi-config nonint do_spi 0 && sudo reboot`; Display-Version in `config.toml` (`model = "epd4in2_V2"`) |
| `git clone`: „Permission denied (publickey)“ | Deploy Key aus Schritt 5 fehlt oder falsch kopiert |
| `auth.py`: „INVALID_CLIENT“ | Client ID/Secret in `config.toml` prüfen (keine Leerzeichen, Anführungszeichen stehen lassen) |
| `auth.py`: „INVALID_CLIENT: Invalid redirect URI“ | Redirect URI im Spotify-Dashboard muss exakt `http://127.0.0.1:8888/callback` sein |
| „403“ oder „user may not be registered“ | Das Konto muss der App-Besitzer sein oder unter **User Management** stehen; Premium nötig |
| Webapp meldet „Fehlende Berechtigung (Spotify: …)“ | `rm .spotify_cache` und `auth.py` erneut ausführen |
| Display/Webapp: „Spotify-Pause – weiter um …“ | Tageskontingent aufgebraucht (Abschnitt 14). Abwarten; Spotify selbst funktioniert normal weiter. Läuft noch eine andere App mit demselben Entwicklerkonto? |
| Display bleibt auf einem Song stehen, Fortschritt bewegt sich nicht | Die Spotify-App am PC hängt: komplett beenden (Taskleiste → Beenden) und neu starten. Inklang wertet so einen Stand nach kurzer Zeit als pausiert |
| Pause meldet „Geht gerade nicht“ | Die Wiedergabe ist vermutlich schon pausiert, oder das Gerät erlaubt es nicht |
| Pi-Lautsprecher spielt nicht, Fortschritt bleibt bei 0 | Altes raspotify mit „error audio key“: `./setup_connect.sh` stellt auf Soloist um (Abschnitt 9) |
| Equalizer ohne Wirkung | System → Equalizer zeigt „läuft nicht“: „Equalizer neu einrichten“; nach Wechsel der Soundkarte ebenfalls neu einrichten. Prüfen: `pactl list short sinks` muss `inklang_eq` zeigen |
| Soloist startet nicht | `journalctl --user -u inklang-soloist -n 50`; API-Key prüfen (`./setup_connect.sh --new-key`); Soundkarte an der Buchse „USB“? |
| Kein Ton oder sehr leise | PipeWire-Lautstärke: `wpctl set-volume @DEFAULT_AUDIO_SINK@ 100%`; Soundkarten mit Reglern: `alsamixer` (F6 → USB-Karte, `M` hebt Stummschaltung auf). DACs mit eigenem Lautstärkeknopf (z. B. Fosi ZD3) haben in alsamixer keine Regler – dann am Gerät regeln und den Eingang auf USB stellen |
| Protokoll: „versucht https auf dem http-Port“ | Harmlos: Browser probiert zuerst https. Verschwindet mit HTTPS (Abschnitt 12) |
| HTTPS: „Zertifikat holen“ scheitert | Nameserver noch nicht umgestellt (ein paar Stunden warten); Token und Adresse prüfen; der Ablauf steht auf der Seite |
| Backup: „NAS ist nicht aufgewacht“ | Wake on LAN am NAS einschalten, MAC prüfen, NAS per Kabel anschließen |
| Pi hängt nachts oder zeigt morgens „Keine Verbindung“ | System → **Stabilität** zeigt Neustarts und WLAN-Aussetzer samt letztem Stand (Strom, Speicher, WLAN). Steht dort „Schutz: fehlt …“, einmal `./update.sh` ausführen. Fängt das WLAN-Problem immer nachts an und endet morgens: WLAN-Zeitschaltung am Router abschalten. Hängt er weiter: Netzteil (5 V, mind. 2,5 A, kurzes Kabel) tauschen. Protokoll der letzten Nacht: `journalctl -b -1 -p warning` |
| Pi startet neu | Netzteil prüfen, System-Seite zeigt Unterspannung und den letzten Stand vor dem Ausfall |
| Admin-Passwort vergessen | `cd ~/spotify-eink && .venv/bin/python users.py passwd NAME` (Namen zeigt `users.py list`) |
| Nach DNS-Umstellung kein Internet | Im Router zurück auf automatische DNS-Server stellen, dann auf der DNS-Seite die Prüfungen ansehen |

Weitere Hilfe: Protokoll mit `journalctl -u spotify-eink -n 100` ansehen oder in der Webapp unter **System → Protokoll**.
