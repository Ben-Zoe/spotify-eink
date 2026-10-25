# Inklang

**Spotify auf E-Ink:** Raspberry Pi Zero 2 W + Waveshare 4.2" zeigt, was läuft – mit Webapp als Fernbedienung, Statistik, Neuheiten, Backup, DNS-Server und HTTPS.

**Version 1.0.0-beta.1** · [Änderungen](CHANGELOG.md) · [Installation](docs/INSTALLATION.md) · [Mitmachen](CONTRIBUTING.md)

![Display: Musik, Podcast, Cover](docs/bilder/display-musik.png)
![Display: Sleep, Wochen-Rückblick, Nachtmodus](docs/bilder/display-leerlauf.png)

<p>
<img src="docs/bilder/webapp-jetzt.png" width="220" alt="Webapp am Handy">
<img src="docs/bilder/webapp-neu.png" width="560" alt="Neu-Seite">
</p>

Funktionen:

- 400×300 E-Ink: aktueller Song **oder Podcast-Folge** (Titel, Interpret/Show, Album, echtes Album- bzw. Podcast-Cover, für E-Ink gerastert)
- Fortschritt als **Balken**, jede Minute aktualisiert (bei V2-Displays per Teil-Refresh ohne Flackern)
- die nächsten 3 Titel aus der Warteschlange
- **„Sleep – Warte auf Musik …"**, wenn 5 Minuten nichts lief (Display geht dann in den Tiefschlaf)
- **Webapp** fürs Handy: Play/Pause/Skip, Lautstärke, Zufall, Lautsprecher wechseln (Spotify Connect), Display-Einstellungen und Live-Bild des Displays
- **Spotify-Connect-Lautsprecher** (optional): Der Pi spielt selbst Musik über eine USB-Soundkarte
- **Verlauf**: alles, was auf deinem Konto lief (jedes Gerät), Podcasts mit „hier aufgehört“ und Weiterhören-Knopf
- **Statistik**: Hörzeit pro Tag/Monat/Jahr, Top-Songs/-Künstler/-Alben/-Podcasts, Genre-Anteile, Hör-Uhrzeiten, Geräte, Serien, neue Entdeckungen
- **Rückblick**: dein eigenes „Wrapped“ für Woche, Monat oder Jahr, mit Hörtyp, teilbarem Bild und „Als Playlist speichern“
- **Musik**: Spotify durchsuchen und abspielen, automatische Playlists, deine Playlists
- **Neu**: neue Alben und Singles der Künstler aus deinen Lieblingssongs, neue Folgen deiner Podcasts, Playlist „Neuheiten“, dazu **Discover Weekly und Release Radar jede Woche gesichert** (mit Archiv)
- **Display-Extras**: Nachtmodus (nur Uhrzeit), Sleep-Bildschirm mit Uhr, Hörzeit heute und QR-Code zur Webapp, Wochen-Rückblick am Sonntag
- **System**: Pi-Werte (Temperatur, Speicher, WLAN, Stromversorgung), alle Einstellungen, Backup aufs NAS (per Knopf und monatlich, weckt ein schlafendes NAS per Wake on LAN), Neustart, Protokoll
- **Login**: mehrere Benutzer mit Rollen (Admin, Mitglied, Gast)
- **DNS-Server** für das Heimnetz: eigene Namen wie `spotify.home`, Werbeblocker, Statistik pro Gerät

Songwechsel erscheinen nach spätestens 15 Sekunden. Alle Werte sind in `config.toml` einstellbar.

## Installation

Schritt für Schritt, inklusive Einkaufsliste und Spotify-Zugangsdaten: **[docs/INSTALLATION.md](docs/INSTALLATION.md)**

Kurzfassung für den Pi:

```bash
git clone git@github.com:Ben-Zoe/spotify-eink.git ~/spotify-eink   # Deploy Key siehe Anleitung
cd ~/spotify-eink && ./install.sh
nano config.toml                     # Spotify Client ID + Secret eintragen
.venv/bin/python auth.py             # einmal bei Spotify anmelden
sudo systemctl start spotify-eink
```

Updates: `./update.sh`

## Webapp

Läuft automatisch mit: **http://eink.local:8080** (Hostname aus der Installation). Am Handy über „Zum Startbildschirm hinzufügen“ wie eine App ablegen.

- Lautsprecher-Liste = deine Spotify-Connect-Geräte. Antippen verschiebt die Wiedergabe dorthin.
- Einstellungen wirken sofort und werden in `settings.json` gespeichert (überschreiben `config.toml`).
- Steuern, Verlauf, Playlists und Neuheiten brauchen zusätzliche Spotify-Berechtigungen. Hast du `auth.py` schon vor diesem Update ausgeführt: `.spotify_cache` löschen und `auth.py` erneut ausführen.
- Beim ersten Öffnen legst du ein **Admin-Konto** an. Weitere Benutzer unter System → Benutzer.
- Die Webapp ist fürs Heimnetz gedacht: nicht per Portfreigabe ins Internet stellen. Verschlüsselt per **HTTPS** mit echtem Zertifikat geht trotzdem, siehe unten.

### Benutzer & Rollen

| Rolle | Darf |
|---|---|
| **Admin** | alles, inklusive System, Backup, DNS und Benutzerverwaltung |
| **Mitglied** | steuern, Musik, Neu, Verlauf, Statistik, Rückblick, Playlist-Einstellungen |
| **Gast** | Jetzt-Seite ansehen und steuern, Musik suchen und abspielen |

- Angemeldet bleiben: 30 Tage pro Gerät. Nach 5 falschen Passwörtern in 10 Minuten ist die Adresse 5 Minuten gesperrt.
- Passwort ändern und „auf allen Geräten abmelden“ unter **Konto**. Ändert ein Admin ein Passwort, sind alle Geräte dieses Benutzers abgemeldet.
- **Admin-Passwort vergessen:** per SSH auf dem Pi `cd ~/spotify-eink && .venv/bin/python users.py passwd NAME` (auch `list`, `add NAME --role admin`, `delete NAME`).
- Passwörter werden nur als Hash (scrypt) in `users.json` gespeichert.

## Pi als Spotify-Connect-Lautsprecher

USB-Soundkarte einstecken, dann:

```bash
./setup_connect.sh "Inklang"
```

Das installiert [raspotify](https://github.com/dtcooper/raspotify) (librespot), findet die USB-Soundkarte und speichert die Anmeldung. Danach einmal in der Spotify-App auf dem Handy das Gerät „Inklang“ auswählen. Ab dann erscheint es auch in der Webapp und im Display-Kopf.

## Verlauf & Statistik

Läuft automatisch mit, Seiten **Verlauf** und **Statistik** in der Webapp.

- **Mitschreiben:** Bei jeder Abfrage (alle 15 s) notiert der Pi, was auf deinem Spotify-Konto läuft, egal auf welchem Gerät, solange der Pi an ist. Ein Song zählt ab 30 s als gehört (wie bei Spotify), darunter als übersprungen. Unter 5 s wird nichts gespeichert.
- **Lücken:** Alle 30 Min holt der Pi zusätzlich Spotifys „Zuletzt gespielt“ (die letzten 50 Songs) und ergänzt, was lief, während er aus war. Podcasts liefert Spotify dort nicht.
- **Vergangenheit importieren:** spotify.com → Konto → Datenschutzeinstellungen → „Erweiterter Streamingverlauf“ anfordern. Die ZIP-Datei aus der Mail auf der Verlauf-Seite hochladen. Doppelte Einträge werden erkannt. Auch die einfachen „Kontodaten“ (letztes Jahr) gehen.
- **Genres:** Spotify liefert Genres nur noch lückenhaft. Fehlende schlägt der Pi im Hintergrund bei [MusicBrainz](https://musicbrainz.org) nach (nur der Künstlername wird gesendet, ca. 1 Künstler alle 3 s). Die feinen Genres werden zu Hauptgenres wie Hip-Hop, Rock oder Elektronik zusammengefasst (`genres.py`). Abschalten: `[history] musicbrainz = false`.
- **Daten:** alles lokal in `history.db` (SQLite). Zum Sichern einfach die Datei kopieren.
- **Sleep-Bildschirm** zeigt zusätzlich, wie lange heute schon gehört wurde.

## Was das Display zeigt

| Situation | Bildschirm |
|---|---|
| Musik oder Podcast läuft | Titel, Cover, Fortschritt, Als Nächstes |
| 5 Min nichts gespielt | **Sleep**: große Uhrzeit, Datum, heute gehört, QR-Code zur Webapp, zuletzt gespielt |
| Sonntag 15–22 Uhr, keine Musik | **Deine Woche**: Hörzeit, Säulen Mo–So, Top-Song, -Künstler, -Genre, Entdeckungen |
| 22–8 Uhr | **Nachtmodus**: nur die Uhrzeit, ohne Flackern (ein Voll-Refresh pro Stunde gegen Geisterbilder) |

Alle Zeiten, Tage und Schalter lassen sich in der Webapp unter **System → Einstellungen** ändern. Die Uhrzeit wird jede Minute per Teil-Refresh aktualisiert.
Der QR-Code enthält `http://<IP-Adresse>:8080`. Hat der Pi im Router eine feste IP, bleibt er gültig; sonst `public_url` in `config.toml` setzen.

## Musik: Suche & automatische Playlists

- **Suche**: Songs, Künstler, Alben, Playlists und Podcasts. ▶ spielt sofort auf dem aktiven Gerät, ≡+ legt Songs/Folgen in die Warteschlange. (Spotify liefert für eigene Apps höchstens 10 Treffer pro Kategorie.)
- **Automatische Playlists** werden in deinem Spotify-Konto angelegt (privat) und täglich um 4 Uhr aktualisiert:

| Playlist | Inhalt |
|---|---|
| Top · letzte 30 Tage | meistgehörte Songs der letzten 30 Tage |
| Dauerbrenner | meistgehörte Songs seit Beginn der Aufzeichnung |
| Lange nicht gehört | mind. 5× gehört, aber seit über 3 Monaten nicht mehr |
| Neu entdeckt | in den letzten 60 Tagen zum ersten Mal und mind. 2× gehört |
| Genre-Mix (optional) | Top-Songs deines meistgehörten Genres der letzten 90 Tage |
| Feierabend (optional) | was du abends 18–23 Uhr am meisten hörst |

Playlists mit zu wenig Daten werden erst angelegt, wenn genug zusammenkommt. Löschst du eine in Spotify, wird sie beim nächsten Durchlauf neu angelegt; abschalten in der Webapp stoppt das.

## Neu: neue Musik & neue Folgen

- **Neue Musik**: Alben, EPs und Singles der letzten 7/30/90 Tage von Künstlern aus deinen **Lieblingssongs**, denen du **folgst** und deinen **30 meistgehörten** Künstlern (jede Quelle abschaltbar). Mit „Ab so vielen Lieblingssongs“ filterst du Zufallstreffer heraus. Antippen spielt ab, „Merken“ speichert das Album in deiner Bibliothek.
- **Neue Folgen** deiner abonnierten Podcasts mit Stand („bei 20:24“, „gehört“). ▶ macht bei angefangenen Folgen an der Stelle weiter.
- **Neu-Markierungen**: alles, was seit deinem letzten Besuch dazugekommen ist. Der Tab „Neu“ zeigt die Anzahl, der Sleep-Bildschirm eine Zeile „Neu für dich: 3 neue Releases, 2 neue Folgen“.
- **Playlist „Neuheiten“** (unter Musik → Automatische Playlists): neue Songs der letzten 30 Tage, täglich aktualisiert.
- Spotify erlaubt eigenen Apps nur ein begrenztes Kontingent. Der Pi liest die Lieblingssongs einmal am Tag, prüft die Künstler verteilt über den Tag (etwa einer alle 4 Sekunden, jeder einmal täglich) und die Podcasts alle 4 Stunden. Beim ersten Start dauert es ein paar Minuten, bis alles da ist.

### Discover Weekly & Release Radar sichern

Spotify sperrt seit November 2024 für neue eigene Apps das **Auslesen** seiner Algorithmus-Playlists. Abspielen geht aber weiterhin, und darauf bauen zwei Wege auf:

1. **Automatisch** (Mo für Discover Weekly, Fr für Release Radar, ab 3:30 Uhr): Der Pi startet die Playlist kurz auf **seinem eigenen Connect-Lautsprecher** (raspotify, siehe „Pi als Spotify-Connect-Lautsprecher“), pausiert sofort, stellt ihn stumm, liest die Warteschlange (alle 30 Songs in zwei Schritten) und stellt danach den vorherigen Zustand wieder her: gleicher Titel, gleiche Stelle, pausiert, gleiche Lautstärke, zurück aufs vorherige Gerät, falls erreichbar. Das passiert **nur, wenn gerade nichts läuft**; sonst versucht er es stündlich wieder.
2. **Nebenbei**: Hörst du Discover Weekly oder Release Radar auf irgendeinem Gerät, merkt sich der Pi die Songs, auch ohne Pi-Lautsprecher.

**Einrichten** auf der Neu-Seite → „Für dich von Spotify“ → Einrichtung: in der Spotify-App bei beiden Playlists ⋯ → Teilen → Link kopieren und einfügen (die Links ändern sich nie). Optional: jede Woche automatisch als eigene Playlist sichern („Discover Weekly KW 42 2026“), sonst per Knopf.

Gut zu wissen: Der Abruf startet die Playlist für einen Sekundenbruchteil. Das zählt nicht als Wiedergabe (erst ab 30 s), kann aber theoretisch als kurzer „Skip“ in Spotifys Empfehlungen einfließen. Wer das nicht möchte, schaltet „Automatisch abrufen“ aus und nutzt nur das Mitschreiben.

## Cover auf dem Display

Das Album- bzw. Podcast-Cover wird geladen, auf 110×110 Pixel verkleinert, für E-Ink aufbereitet (Kontrast, Mitteltöne, Schärfe) und gerastert. Standard ist **Atkinson** (klare Konturen), alternativ **Floyd-Steinberg** (mehr Graustufen), umschaltbar unter System → Einstellungen. Cover werden in `cache/covers` zwischengespeichert (max. 300). Das Noten- bzw. Mikrofon-Symbol erscheint nur, wenn kein Cover geladen werden kann (z. B. ohne Internet).

## HTTPS

Unter **System → HTTPS** (nur Admin). Echtes Let's-Encrypt-Zertifikat für eine Adresse wie `ben-eink.dedyn.io`, **ohne offenen Port im Router**: Der Pi beweist über einen kurzen DNS-Eintrag beim Anbieter, dass ihm die Adresse gehört ([acme.sh](https://github.com/acmesh-official/acme.sh), wird automatisch geladen).

- Anbieter: **deSEC** (empfohlen, kostenlos), dynv6, ipv64, DuckDNS oder Cloudflare mit eigener Domain. Adresse und Token eintragen, „Zertifikat holen“, einschalten.
- Im Heimnetz zeigt die Adresse auf den Pi: automatisch, wenn der Pi dein DNS-Server ist; sonst setzt der Pi den öffentlichen Eintrag auf seine Heimnetz-IP (deSEC, DuckDNS) und in der Fritz!Box braucht es eine Ausnahme beim DNS-Rebind-Schutz – die Seite sagt Bescheid.
- Erneuerung automatisch etwa 30 Tage vor Ablauf, ohne Neustart. `http://Adresse` leitet auf https um, über die IP-Adresse bleibt `http://…:8080` erreichbar.

## DNS-Server

Unter **System → DNS** (nur Admin). Der Pi beantwortet dann die DNS-Anfragen deines Heimnetzes.

- **Eigene Namen**: `spotify.home` zeigt immer auf den Pi (Webapp unter `http://spotify.home:8080`), dazu beliebige weitere wie `nas.home → 192.168.178.20`. Namen aus dem Router (z. B. `nas.fritz.box`) funktionieren weiter.
- **Werbeblocker**: HaGeZi Light/Normal/Pro oder StevenBlack, eigene Listen, „Immer erlauben“, 10 Minuten pausieren. Listen werden wöchentlich aktualisiert. Unterdomains werden mitgesperrt, 160.000 Einträge brauchen rund 15 MB Speicher.
- **Statistik** der letzten 24 Stunden: Anfragen, blockiert, Geräte, häufigste Domains; blockierte Domains mit einem Tipp erlauben.
- **Weiterleitung** an Quad9 (Standard), Cloudflare, Google oder eigene Server.
- **Im Router eintragen**: Die Seite erklärt zwei Varianten für die Fritz!Box. Variante A (ausfallsicher): Router fragt den Pi, mit öffentlichem DNS als Ersatz. Variante B: Router verteilt den Pi an alle Geräte, dafür Statistik pro Gerät.
![DNS-Seite](docs/bilder/webapp-dns.png)

- Technik: dnsmasq; die Webapp erzeugt nur Dateien, übernommen werden sie von einem kleinen Hilfsprogramm (`dnsctl.py`, per sudo), das jede Zeile gegen eine Positivliste prüft.
- **Webapp ohne `:8080`**: in `config.toml` unter `[web]` `port = 80` setzen und neu starten.

## Rückblick

Woche, Monat oder Jahr, mit Pfeilen durchblätterbar: Minuten gehört, Hörtyp (z. B. „Nachteule & Entdecker“, abgeleitet aus Uhrzeiten, neuen Songs, Podcasts und Skips), Top-Song, Top-Künstler, Genres, Momente (erster Song, Dauerschleife, stärkster Tag, Serie) und Podcasts.
**Als Bild teilen** erzeugt ein 1080×1350-Bild (am Handy direkt das Teilen-Menü), **Top 50 als Playlist speichern** legt eine Playlist „Rückblick 2026“ an.

## System & Backup

- **Werte**: CPU-Temperatur (mit 24-h-Verlauf), Last, Arbeitsspeicher, SD-Karte, WLAN, Stromversorgung (meldet Unterspannung, die häufigste Ursache für Probleme beim Pi Zero), Spotify Connect, Verlauf.
- **Backup**: unter System → Backup NAS-Adresse, Freigabe, Benutzer und Passwort eintragen, **Verbindung testen**, **Jetzt sichern**. Funktioniert mit SMB 2/3 (Synology, QNAP, Fritz!Box-NAS, Windows-Freigaben). Alternativ „Ordner“, z. B. für ein per NFS eingehängtes NAS.
  - Inhalt: `history.db`, `config.toml`, `settings.json`, Spotify-Anmeldung, Anleitung zum Wiederherstellen.
  - Automatisch einmal im Monat (Tag/Uhrzeit wählbar); war der Pi aus oder das NAS nicht erreichbar, wird es nachgeholt (alle 6 h neuer Versuch). Ein manuelles Backup zählt für den Monat.
  - Es werden die letzten 12 Backups behalten (einstellbar).
  - Das NAS-Passwort steht in `settings.json` (nur für deinen Benutzer lesbar) und wird nie an den Browser geschickt.
- **Gerät**: Display neu zeichnen, App neu starten, Pi neu starten, herunterfahren (`install.sh` richtet die nötige sudo-Regel ein).
- **Protokoll**: die letzten Log-Zeilen, auf Wunsch nur Warnungen.

## Testen ohne Pi

Am PC (Python ≥ 3.11, `pip install pillow spotipy flask`):

```bash
python main.py --fake --preview live.png   # Webapp auf http://localhost:8080 (beim ersten Öffnen Admin anlegen), simulierte Wiedergabe, Demo-Verlauf und Demo-DNS
python main.py --demo music   --preview music.png
python main.py --demo podcast --preview podcast.png
python main.py --demo sleep   --preview sleep.png
python main.py --preview live.png          # echte Spotify-Daten, schreibt alle 60 s ein PNG
```

## Fehlersuche

| Problem | Lösung |
|---|---|
| Display bleibt leer, Log hängt bei „busy" | Modell in `config.toml` falsch (V1 vs. V2) oder Kabel BUSY/RST prüfen |
| Bild verrauscht / Geisterbilder | `partial_refresh = false` |
| Bild steht auf dem Kopf | `rotate = 180` |
| `403` / „user may not be registered" | App-Besitzer braucht Premium; eigenes Konto unter *User Management* der App eintragen |
| Uhrzeit falsch | `sudo raspi-config` → Localisation → Timezone |
| Webapp: „Fehlende Berechtigung" | `.spotify_cache` löschen, `auth.py` neu ausführen |
| Pi fehlt in der Lautsprecher-Liste | Einmal in der Spotify-App auswählen; `journalctl -u raspotify -f` prüfen |
| Kein Ton | `alsamixer` (F6 → USB-Karte) Lautstärke hoch; `aplay -l` zeigt, ob die Karte erkannt wird |
| Statistik leer | Läuft erst ab Einrichtung mit; Vergangenheit über „Älteren Verlauf importieren“ |
| Viele „Ohne Genre-Angabe" | Normal direkt nach Import, die Genres werden im Hintergrund nachgeladen (Hinweis unter den Genres) |
| QR-Code führt ins Leere | Pi hat eine neue IP bekommen: im Router feste IP vergeben oder `public_url` setzen |
| Backup: „Anmeldung fehlgeschlagen" | Benutzer/Passwort des NAS prüfen; bei Synology muss der Benutzer Schreibrechte auf die Freigabe haben |
| Backup: „Freigabe gibt es nicht" | Name der Freigabe (nicht des Ordners darin) eintragen, z. B. `backup` |
| Discover Weekly: „Pi-Lautsprecher nicht gefunden" | `setup_connect.sh` ausführen und den Lautsprecher einmal in der Spotify-App auswählen; Name unter Einrichtung prüfen |
| Discover Weekly: „keine Warteschlange geliefert" | Spotify hat den Abruf abgelehnt. „Nebenbei mitschreiben“ funktioniert weiter; Log prüfen |
| Neu-Seite bleibt leer | Beim ersten Start ein paar Minuten warten; „Fehlende Berechtigung“ → `.spotify_cache` löschen, `auth.py` neu ausführen |
| Statt Cover nur ein Symbol | Pi hat kein Internet oder Spotify liefert kein Bild; Log prüfen („Cover konnte nicht geladen werden“) |
| Playlists: „Fehlende Berechtigung" | `.spotify_cache` löschen, `auth.py` neu ausführen (neue Rechte für Playlists) |
| Neustart-Knopf: „Dafür fehlen Rechte" | `install.sh` erneut ausführen (legt `/etc/sudoers.d/spotify-eink` an) |
| Admin-Passwort vergessen | `.venv/bin/python users.py passwd NAME` per SSH |
| DNS: „Startet nicht“ | `journalctl -u dnsmasq -n 30`; läuft auf dem Pi schon ein anderer DNS-Dienst (z. B. Pi-hole) auf Port 53? |
| Geräte haben kein Internet, wenn der Pi aus ist | Variante A im Router nutzen (Pi plus öffentlicher Ersatz-DNS) |
| Knacksen bei Musik | Display-Refresh kostet kurz CPU; `refresh_seconds` erhöhen oder Bitrate in `/etc/raspotify/conf` auf 160 |

## Dateien

| Datei | Zweck |
|---|---|
| `main.py` | Hauptschleife: Abfragen, Sleep-Logik, Refresh-Takt |
| `spotify_client.py` | Spotify Web API (Wiedergabe inkl. Podcasts, Warteschlange) |
| `render.py` | Layout aller Bildschirme |
| `display.py` | Waveshare-Treiber, Teil-/Voll-Refresh, PNG-Vorschau |
| `core.py` | Konfiguration, Einstellungen, gemeinsamer Zustand |
| `webapp.py`, `web/*.html`, `web/style.css` | Webapp (Flask): Jetzt, Musik, Neu, Verlauf, Statistik/Rückblick, System, DNS, Benutzer, Konto, Login |
| `history.py` | Mitschreiben, Lücken füllen, Import des Spotify-Datenexports |
| `stats.py` | Auswertungen für Verlauf & Statistik |
| `genres.py` | Hauptgenre-Zuordnung, Nachladen über Spotify/MusicBrainz |
| `playlists.py` | Automatische Playlists |
| `releases.py` | Neuheiten: Bibliothek lesen, Künstler prüfen, neue Podcast-Folgen |
| `mixes.py` | Discover Weekly & Release Radar wöchentlich sichern |
| `users.py` | Benutzer, Rollen, Passwörter; auch als Kommandozeile |
| `dns.py`, `dnsctl.py` | DNS-Server: Konfiguration, Blocklisten, Statistik; Root-Hilfsprogramm mit Positivliste |
| `backup.py` | Backup auf NAS (SMB) oder Ordner |
| `tls.py` | HTTPS: Zertifikat über acme.sh (DNS-Nachweis), Erneuerung |
| `updater.py` | Updates per Knopf mit automatischem Zurücksetzen |
| `scheduler.py` | Zeitplaner: tägliche Playlists, monatliches Backup, Temperatur-Verlauf |
| `sysinfo.py` | Systemwerte des Pi |
| `web/nav.js` | gemeinsame Navigation aller Seiten |
| `fake_spotify.py` | Simulierte Wiedergabe für `--fake` |
| `auth.py` | Einmaliger Login ohne Browser auf dem Pi |
| `install.sh`, `spotify-eink.service` | Installation & Autostart |
| `update.sh` | Neueste Version holen und neu starten |
| `docs/INSTALLATION.md` | Ausführliche Installationsanleitung |
| `setup_connect.sh` | Spotify-Connect-Lautsprecher (raspotify + USB-Soundkarte) |

## Mitwirkende

| | Wer | Beitrag |
|---|---|---|
| <img src="https://github.com/Ben-Zoe.png" width="40" alt=""> | [**Ben-Zoe**](https://github.com/Ben-Zoe) | Idee, Anforderungen, Hardware, Tests |
| <img src="https://github.com/anthropics.png" width="40" alt=""> | **Claude** (Anthropic) | Code, Design der Webapp, Dokumentation |
