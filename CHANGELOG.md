# Änderungen

## Unveröffentlicht

### Neu
- **Mix-Sicherung auf dem Display:** Der Leerlauf-Bildschirm (7,5") zeigt unten rechts, ob Release Radar bzw. Discover Weekly gesichert wurde („✓ Release Radar gesichert (30 Songs)“, bei Fehlern rot „✗ … nicht gesichert“) – vom Abruf bis zum nächsten Tag 12 Uhr
- **Wetter:** nach einem Fehler schon nach 1, 2, 4, 8 Minuten neuer Versuch statt erst nach 10 (z. B. wenn das Netz beim Start noch nicht da ist), verständliche Fehlermeldung statt der rohen Python-Meldung
- **Umzug per Knopf:** Unter System → *Umzug von einem anderen Inklang* holt ein neues Gerät den kompletten Stand eines alten (Verlauf, Einstellungen, Benutzer, Layouts, Spotify-Anmeldung, HTTPS, eigenes Bild). Display-Einstellungen und Wetter bleiben vom neuen Gerät, der bisherige Stand wird vorher gesichert, auf Wunsch fährt das alte Gerät danach herunter. Das alte Gerät braucht dafür diese Version (`/api/migrate/export`)
- **System-Update per Knopf:** Unter System → Software → *Betriebssystem* zeigt die Webapp, welche Pakete aktualisiert werden können, und installiert sie auf Wunsch (wie `apt update` + `full-upgrade` + `autoremove`), danach Neustart. Fortschritt im Sperrbildschirm, bei Fehlern kein Neustart und das Protokoll auf der Seite. Braucht einmal `./update.sh`
- **SD-Karte schonen:** `install.sh`/`update.sh` richten zram statt Swap auf der Karte, `noatime` und ein sparsameres Systemprotokoll ein (`tools/sd-schonen.sh`)
- **Mehr auf dem 7,5"-Panel:** Nachtruhe mit dem Wetter für morgen und Sonnenaufgang, Leerlauf mit Sonnenauf- und -untergang, Wochen-Rückblick mit Rot (bester Tag, Zahlen)
- **CPU-Temperatur auf anderen Boards:** Inklang nimmt den wärmsten CPU-Fühler (beim Radxa Cubie A7Z die großen Kerne) statt blind den ersten
- **Leerlauf auf dem 7,5"-Panel wie am Pi:** große Uhr, Datum, heute gehört, „Warte auf Musik …“, QR-Code und „Zuletzt“, dazu das Wetter (heute und vier Tage) statt der Wochen-Säulen. Die Uhr wird alle 5 Minuten weitergestellt (`display.idle_redraw_minutes`). `--demo … --hd` zeigt jetzt die großen Ansichten
- **Wetter, Erscheinungsjahr und Rot auf dem 7,5"-Panel:** „Jetzt läuft“ zeigt unter einem etwas kleineren Cover (300 px) das Wetter von heute und den nächsten drei Tagen (Open-Meteo, ohne Konto; Ort unter System → Einstellungen → Wetter suchen), in der Albumzeile das Erscheinungsjahr und bis zu drei Kacheln nebeneinander. Rot als Akzent für Zahlen, „Neu“, Warteschlangen-Nummern, Höchstwerte und Sonne. Der Treiber `hd7in5b_gpiod` beschreibt dafür jetzt auch die Rot-Ebene; auf Schwarzweiß-Panels wird Rot zu Schwarz. Die Display-Vorschau in der Webapp zeigt das Rot mit und passt sich dem Seitenverhältnis des Panels an (vorher wurde das 7,5"-Bild auf 4:3 gestaucht). Singles zeigen „Single“ statt den Songtitel ein zweites Mal als Album
- **Eigene Ansichten für 7,5" HD (880 × 528):** großes Cover, Titel, Interpret, Album und Länge, Kacheln mit „× gehört“, Platz im Monat, erstes Mal gehört, heute gehört, dazu die nächsten drei Songs (Titel und Interpret in eigenen Zeilen, nichts mitten abgeschnitten). Schrift ab 17 px, Beschriftungen fett, Linien 3 px, damit auf dem Panel nichts ausfranst; Cover mit mehr Kontrast und ohne einzelne lose Rasterpunkte, die auf E-Ink grau wirken. Leerlauf mit Datum, Hörzeit heute, der Woche als Säulen und QR-Code; Nachtruhe mit Mond statt Uhr; eigener Wochen-Rückblick. Ohne Fortschrittsbalken und laufende Uhr, weil das Bild nur bei Songwechsel neu gezeichnet wird
- **Neu zeichnen nur bei Songwechsel:** Neue Einstellung `display.redraw` (`auto`, `track`, `minute`). Bei `auto` zeichnen Panels ohne Teil-Refresh nur noch bei Songwechsel, Pause und Moduswechsel statt jede Minute. Ein neuer Song muss 3 Sekunden stehen (`redraw_delay`), wer durchskippt, löst nur einen Refresh aus
- **7,5"-HD-Display an anderen Boards:** Neuer Treiber `hd7in5b_gpiod` für 880 × 528-Panels mit SSD1677 (z. B. HINK-E075A07) über spidev und libgpiod, Pins einstellbar in `[display.pins]` (Standard: Radxa Cubie A7Z mit Waveshare-HAT, Schalter *Display Config* auf A). Bis es eigene Ansichten gibt, werden die bisherigen gleichmäßig vergrößert. Dazu `tools/epd_test.py` mit Testbild, Pin-Prüfung, Fehlersuche (`--probe`), SPI-Test (`--loop`) und Zeitmessung (`--bench`)
- **Andere Boards (z. B. Radxa Cubie A7Z):** `install.sh` erkennt Nicht-Pi-Systeme, überspringt `raspi-config` und Pi-Pakete, nutzt libgpiod und richtet den Hardware-Watchdog nur ein, wenn es einen gibt. Der WLAN-Wächter erkennt den WLAN-Treiber selbst statt fest `brcmfmac`. Mit `display.model = "none"` oder wenn der Display-Treiber nicht startet, läuft Inklang ohne Display weiter statt abzustürzen. Auf dem Pi nach dem Update einmal `./update.sh` ausführen

## 1.0.0-beta.3 – 8. Dezember 2026

Update per Knopf unter System → Software. Für den Fernzugriff über Tailscale und den schnelleren WLAN-Wächter einmal `./update.sh` per SSH.

### Neu
- **Design aus core-ui:** Farben, Formen und allgemeine Bausteine (Knöpfe, Schalter, Regler, Segmentschalter, Navigation, Felder) kommen jetzt aus dem eigenen Paket [core-ui](https://github.com/Ben-Zoe/core-ui), das sich auch für andere Web-Apps nutzen lässt. Aussehen bleibt gleich; `style.css` und `modern.css` sind deutlich kürzer. Die Bühnenfarbe färbt jetzt auch Regler und Schalter
- **Tagesverlauf geht mit dem Zeitraum mit:** Die Kurve oben in der Statistik zeigt bei Woche, Monat, Jahr und Gesamt einen durchschnittlichen Tag im gewählten Zeitraum, mit Werktagen und Wochenende getrennt. „Heute“ mit Vorhersage bleibt per Umschalter
- **WLAN-Qualität unter System:** Signalstärke, Datenrate, Paketverlust und Antwortzeit zum Router jede Minute, Verlauf der letzten 24 Stunden, Ausfälle der letzten 7 Tage und Tipps bei schwachem Signal oder abendlichen Ausfällen
- **WLAN-Wächter reagiert schneller:** prüft alle 30 Sekunden statt alle 2 Minuten (3 Pings statt einem, damit ein einzelnes verlorenes Paket nicht als Ausfall zählt) und greift nach Dauer des Ausfalls ein – neu verbinden ab 30 s, Netzwerkdienst ab 1,5 Min, Treiber ab 3 Min. Aus 8 Minuten Ausfall wird meist unter eine. Braucht einmal `./update.sh`
- **Soloist holt sich die Wiedergabe zurück:** Verliert Soloist mitten in der Wiedergabe die Spotify-Sitzung (seit Soloist 1.3.10 z. B. beim „Zurück“ in der Spotify-App), wird Inklang automatisch wieder aktives Gerät und spielt weiter – erst über Soloist selbst, notfalls über die Web API. Höchstens einmal pro 2 Minuten, ein bewusster Gerätewechsel bleibt unberührt
- **Soloist-Fehlersuche:** In `~/.config/inklang/soloist.env` lassen sich der Zwischenspeicher (`INKLANG_SOLOIST_CACHE`, 0 = aus) und zusätzliche Soloist-Optionen (`INKLANG_SOLOIST_EXTRA`) einstellen. Verliert Soloist die Spotify-Sitzung, steht das jetzt im Protokoll
- **Statistik → Heute:** Kurve mit der Hörzeit pro Stunde und einer Vorhersage für den restlichen Tag, dazu die übliche Spanne und die Zeit, in der du wohl am meisten hörst. Grundlage sind die letzten 7 Tage und derselbe Wochentag der Vorwochen; was heute schon lief, passt den Rest an. Umschaltbar auf „aufsummiert“
- **Fernzugriff über Tailscale:** neue Seite System → Fernzugriff. Tailscale per Knopf installieren, anmelden, ein- und ausschalten, optional HTTPS unter `…ts.net`. Inklang ist dann unterwegs erreichbar, ohne Portfreigabe. Braucht einmal `./update.sh` per SSH (neue Rechte für die Installation)
- **Zwei Stile für die Webapp:** „Papier“ (wie bisher) und „Modern“ (wie die Bühne: Glas-Karten, runde Knöpfe, Farbverläufe), jeweils hell, dunkel oder automatisch. Jeder wählt unter Konto → Darstellung selbst; den Standard legt ein Admin unter System → Einstellungen fest. Die Bühne folgt dem Stil, auch hell und im flachen Papier-Look. Anmeldeseite, Update-/Neustart-Hinweis, „Seite nicht gefunden“ und die Farben beim Start vom Handy-Startbildschirm passen sich ebenfalls an; die Anmeldeseite merkt sich dafür den zuletzt benutzten Stil im Browser
- **Layouts fürs Display:** neuer Tab „Layout“ (Admins) mit sechs Vorlagen und einem Baukasten für eigene Layouts – Bausteine ziehen und skalieren, Eigenschaften einstellen, Live-Vorschau vom Pi mit echten und Beispieldaten, Rückgängig, Export/Import. „Aufs Display“ macht ein Layout aktiv; Klassisch bleibt Standard und unverändert. Eigene Layouts sind im Backup

### Aufgeräumt
- **Ordnerstruktur:** Der Python-Code liegt jetzt im Ordner `inklang/`, im Projektordner bleiben nur die Startpunkte (`main.py`, `auth.py`, `users.py`), Skripte und Daten. Befehle wie `.venv/bin/python auth.py` und `./update.sh` bleiben gleich; den Equalizer richtet man per SSH jetzt mit `.venv/bin/python -m inklang.eq install` ein

### Behoben
- **Mix-Abruf „Pi-Lautsprecher nicht gefunden“:** Ist Soloist angemeldet, taucht bei Spotify aber nicht auf, weckt Inklang ihn jetzt selbst auf und versucht es erneut. Klappt es nicht, sagt die Meldung genau, woran es liegt (keine USB-Soundkarte angeschlossen, Soloist läuft nicht, bei Spotify abgemeldet oder nicht sichtbar)
- **Statistik „big is null“:** Schlug das Laden einmal fehl (z. B. kurzer Netz-Aussetzer), warf die Seite ihren Inhalt weg und jeder weitere Klick scheiterte bis zum Neuladen. Jetzt erscheint nur eine Meldung, der nächste Klick lädt normal
- **Log weniger laut bei Netz-Aussetzern:** Zeitüberschreitungen beim Abgleich des Verlaufs mit Spotify erscheinen als eine Zeile statt als Traceback, neuer Versuch nach 5 statt 30 Minuten
- **Wiedergabe nach Soloist-Neuanmeldung zurückholen:** Der Weg über die Spotify Web API scheiterte an einem Programmfehler und griff deshalb nie
- Weiterhören: Podcast-Folgen, die woanders zu Ende gehört wurden (Auto, Pi aus), blieben als „angefangen“ stehen. Inklang fragt jetzt bei Spotify nach dem echten Stand (sparsam, höchstens alle 6 Stunden je Folge) und übernimmt auch, wenn woanders weitergehört wurde. Neu: Knopf „Fertig“ zum Ausblenden von Hand

## 1.0.0-beta.2 – 25. Oktober 2026

Erste Version nach der Einrichtung auf echter Hardware. Update per Knopf unter System → Software; einmal `./update.sh` per SSH, falls die Seite das meldet.

### Neu
- **Pi-Lautsprecher mit Spotify Soloist** statt raspotify/librespot (das bei neueren Spotify-Konten mit „error audio key“ nichts mehr abspielt): `setup_connect.sh` entfernt raspotify, installiert PipeWire und Soloist als Dienst unter deinem Benutzer, wählt die USB-Soundkarte und holt wöchentlich die neue Soloist-Version (Spotify lässt jede nach 90 Tagen ablaufen; abgelaufene Version wird beim Start sofort ersetzt). Der API-Key liegt nur für dich lesbar in `~/.config/inklang/soloist.env`
- **Status direkt vom Pi-Lautsprecher:** Läuft Musik über Soloist, liest Inklang Titel, Fortschritt und Warteschlange über dessen lokale Schnittstelle – sofortige Anzeige, keine Spotify-Anfragen. System-Seite zeigt den Lautsprecher-Status
- Standardname im Heimnetz jetzt `inklang.home`
- **Stabilität** (gegen „hängt nachts“, „morgens keine Verbindung“): Wachhund startet Inklang neu, wenn Hauptschleife oder Webapp hängen; WLAN-Wächter holt das WLAN zurück (neu verbinden, Netzwerkdienst, Treiber, notfalls Neustart höchstens alle 6 h); Hardware-Watchdog startet einen komplett hängenden Pi neu; Protokoll bleibt über Neustarts erhalten. Blackbox mit Minutenwerten: System → Stabilität zeigt nach einem Ausfall den letzten Stand und die wahrscheinliche Ursache (Unterspannung, Speicher, Hitze, WLAN), listet WLAN-Aussetzer und erkennt WLAN-Nachtschaltungen. Braucht einmal `./update.sh`
- Jetzt: Läuft nichts, stehen unter „Als Nächstes“ **Lieblingssongs** und die zwei zuletzt angefangenen **Podcast-Folgen** zum Antippen. Ohne aktives Gerät spielt Inklang auf dem Pi-Lautsprecher
- **Hinweis bei Update und Neustart** auf allen offenen Seiten: Während ein Update installiert wird oder Inklang bzw. der Pi neu startet, liegt eine Fläche mit den Schritten über der Seite (nichts versehentlich antippen); ist der Pi wieder da, lädt die Seite von selbst neu und bestätigt „Update installiert · jetzt Version …“. Ohne Verbindung zum Pi erscheint „Keine Verbindung zum Pi“
- Neu: Play-Symbol auf dem Cover beim Drüberfahren in den Songlisten
- **Equalizer** für den Pi-Lautsprecher unter System → Equalizer: 10 Bänder, Voreinstellungen, Frequenzgang-Kurve, live ohne Aussetzer, automatischer Übersteuerungsschutz. `setup_connect.sh` richtet ihn mit ein, sonst per Knopf auf der Seite
- Seite Neu: Zeitraum 1 Tag, 3 Tage (Standard), 7, 30 oder 90 Tage
- Seite Neu: verständliche Meldungen, wenn Discover Weekly/Release Radar nicht abgerufen werden kann (statt „Fehler 409“), mit „Pausieren und abrufen“ bzw. „Nochmal versuchen“
- **Eigenes Icon** für Browser-Tab, Lesezeichen und Startbildschirm (iPhone/Android, als App installierbar); Seitentitel „Inklang · Musik“ usw.
- **Wake on LAN fürs Backup:** schläft das NAS, weckt der Pi es vor dem Backup (und beim Verbindungstest) und wartet, bis die Freigabe erreichbar ist (wiederholt den Weckruf alle 30 s, Höchstdauer einstellbar). MAC-Adresse per Knopf ermitteln, „NAS aufwecken“ zum Testen
- **Neuer Name: Inklang.** Display-Kopfzeile, Webapp, Rückblick-Bild, Playlist-Beschreibungen und Standardname des Pi-Lautsprechers. Ordner, Dienst (`spotify-eink`) und Pfade bleiben, damit nichts neu eingerichtet werden muss; ein Pi-Lautsprecher mit dem alten Namen „Spotify Display“ wird weiter erkannt
- **HTTPS mit echtem Let's-Encrypt-Zertifikat** unter System → HTTPS: deSEC, dynv6, ipv64, DuckDNS oder Cloudflare; Nachweis per DNS, kein offener Port; Adresse zeigt im Heimnetz automatisch auf den Pi (eigener DNS-Server oder öffentlicher Eintrag auf die Heimnetz-IP); automatische Erneuerung ohne Neustart; `http://Adresse` leitet um; QR-Code zeigt die https-Adresse; Zertifikat ist im Backup
- **Updates per Knopf** unter System → Software: prüft alle 6 Stunden, zeigt „Was ist neu?“, installiert ohne SSH und startet neu; bei Fehlern automatisch zurück auf die bisherige Version, „Vorherige Version wiederherstellen“ jederzeit. Punkt am Zahnrad, wenn ein Update bereitliegt. Hinweis, wenn Systemteile ein `./update.sh` per SSH brauchen
- **Mehr Genres:** Apple Music (iTunes-Suche) und Deezer statt MusicBrainz (kannte nur gut 10 % der Künstler; bereits gefundene Genres bleiben). Künstler, die bisher ohne Genre blieben, werden dort noch einmal nachgeschlagen. Schalter heißt jetzt `[history] online_genres` (alter Name `musicbrainz` gilt weiter)
- Statistik → Geräte: **Namen per Doppelklick umbenennen** (am Handy zweimal tippen), gilt auch im Verlauf und im Rückblick; Songs ohne Gerät heißen jetzt „Nachgetragen (Gerät unbekannt)“ mit kurzer Erklärung
- Jetzt: keine Trennlinien mehr zwischen den Display-Schaltern
- **Neue Seite „Bühne“** (Tab neben Jetzt): sechs Darstellungen (Ring, Röhren, Balken, Säulen, Welle, Linie), eine wählbare Farbe für alle oder die Farben des Covers, Steuerknöpfe wie auf Jetzt, Vollbild mit wach gehaltenem Bildschirm und ausblendender Bedienung, Fakten zum Song aus deinem Verlauf. Live zur Musik, wenn der Pi-Lautsprecher spielt (Spektrum per numpy, nur solange jemand zuschaut); sonst Muster nach Wahl, pro Song leicht anders. Braucht für Live einmal `./update.sh` (installiert numpy)
- Jetzt: „Zurück“ springt nach den ersten 10 Sekunden eines Songs an dessen Anfang, erst ein zweiter Druck geht zum vorherigen Titel (wie in der Spotify-App)
- Jetzt: **Wiederholen-Knopf** (aus → Playlist/Album → Song), zeigt den Modus auch, wenn er in der Spotify-App umgestellt wurde
- **Eigenes Bild aufs Display** (Jetzt → Display): Schalter plus „Bild auswählen“; das Bild wird für E-Ink gerastert, wahlweise füllend oder ganz gezeigt, und bleibt gespeichert. Handyfotos werden richtig gedreht, Transparenz wird weiß
- **Display und Pi** auf der Seite Jetzt (nur Admin): Display aus-/einschalten (weiß, Verlauf zählt weiter; bleibt nach Neustart aus), App neu starten, Pi neu starten, Herunterfahren. Die Knöpfe auf der System-Seite sind dafür weg
- **Automatisch abmelden** nach 30 Minuten ohne Bedienung (einstellbar, 0 = nie). Hintergrund-Abfragen zählen nicht, Tippen und Scrollen schon

### Behoben
- Jetzt: Zufallswiedergabe zeigt den neuen Stand sofort (mit Hinweis unten wie beim Wiederholen), statt erst nach Sekunden oder kurz zurückzuspringen
- „Zurück“ beim ersten Song einer Playlist oder eines Albums: statt „Geht gerade nicht“ beginnt der Song jetzt von vorn (wie in der Spotify-App)
- Seite Neu: Meldung „Wird abgerufen …“ war auf ein Wort pro Zeile zusammengedrückt (Klassenname doppelt belegt)
- Statistik „Am meisten gehört“ (und Entdeckungen): Künstlername stand etwas weiter links als der Songtitel
- `setup_connect.sh` ohne USB-Soundkarte: Inklang läuft jetzt stumm (Ausgabe nach /dev/null) statt an der fehlenden Tonausgabe zu scheitern – reicht fürs Sichern von Discover Weekly/Release Radar
- `setup_connect.sh` brach mit „/etc/raspotify/conf fehlt“ ab, obwohl raspotify installiert war: raspotify macht den Ordner nur für root lesbar, die Prüfung läuft jetzt mit sudo
- Protokoll: „ERROR werkzeug … code 400, Bad request version ('\x00…')“ bei jedem Aufruf aus Browsern, die zuerst https probieren. Jetzt einmal am Tag pro Gerät ein Hinweis statt Fehler; echte fehlerhafte Anfragen werden weiter gezeigt
- Automatische Playlists zeigten nach einer Spotify-Sperre dauerhaft „Spotify-Limit erreicht … um 19:30 Uhr“. Jetzt: „wird automatisch nachgeholt“, und der Zeitplaner holt die Aktualisierung nach Ablauf der Sperre nach (auch nach einem Neustart)
- **Spotify-Limit:** Spotify gibt neuen Apps nur ein Tageskontingent. Beim ersten Start war es nach gut einer halben Stunde aufgebraucht (Neuheiten- und Genre-Suche fragten alle 3–4 Sekunden), danach hing die App bis zu 24 Stunden, weil spotipy das „Retry-After“ abwartete. Jetzt:
  - 429 wird nie automatisch abgewartet; die App merkt sich die Sperre, sperrt nur die betroffene Aufrufart (z. B. Pause), fragt dort alle 10 Minuten einmal nach (Spotify hebt Sperren oft früher auf) und zeigt „Spotify-Pause – weiter um …“ auf Display und Webapp
  - Hintergrundaufgaben teilen sich ein Budget (Standard 20 Anfragen pro Stunde, `background_per_hour`)
  - Abfrage beim Abspielen alle 30 s plus genau zum Songende, im Leerlauf alle 2 Minuten, nachts alle 5 Minuten, bei offener Webapp alle 10 s
  - Warteschlange nur bei Songwechsel, Künstler-Neuheiten einmal pro Woche, Podcasts zweimal täglich, Genres zuerst über MusicBrainz
  - System-Seite zeigt die Spotify-Anfragen des Tages
- Neustart (update.sh, systemctl restart) dauerte 1–2 Minuten: SIGTERM wurde von der abgesicherten Hauptschleife abgefangen; jetzt sofort, mit Notbremse nach 15 s und TimeoutStopSec=20
- Webapp blieb stehen (Fortschritt „unter 1 Min“, Regler sprang zurück), wenn das Display nicht reagierte: Das Display zeichnet jetzt in einem eigenen Thread, wartet höchstens 30 s auf die BUSY-Leitung und meldet den Fehler in der Webapp
- Suche, Neuheiten und Podcast-Folgen scheiterten mit „Fehlende Berechtigung“ (market=from_token entfernt)
- Fehlermeldungen von Spotify werden im Klartext angezeigt und protokolliert
- Hängengebliebener Status der Spotify-App am PC („spielt“, Fortschritt steht) wird als pausiert gewertet – Display bleibt nicht mehr ewig auf einem Song stehen
- Neuheiten: Künstler-Alben mit limit=10 (Spotify lehnt 20 inzwischen ab); allgemein wird bei „Invalid limit“ automatisch mit 10 wiederholt
- WLAN-Stromsparmodus wird bei der Installation abgeschaltet (Pi Zero 2 W fiel aus dem Netz)

## 1.0.0-beta.1 – 14. Oktober 2026

Erste öffentliche Beta.

### Display
- Aktueller Song oder Podcast mit echtem Album-/Podcast-Cover (Atkinson-Rasterung), Fortschrittsbalken, nächste 3 Titel
- Sleep-Bildschirm mit Uhrzeit, „heute gehört“, Neuheiten-Hinweis und QR-Code zur Webapp
- Nachtmodus (22–8 Uhr nur Uhrzeit), Wochen-Rückblick am Sonntag ab 15 Uhr
- Teil-Refresh ohne Flackern (Waveshare 4.2" V2)

### Webapp
- **Login mit mehreren Benutzern** und Rollen (Admin, Mitglied, Gast), Erst-Einrichtung, 30 Tage angemeldet bleiben, Schutz gegen Passwort-Raten und fremde Seiten
- Steuerung, Lautstärke, Spotify Connect (Gerätewechsel)
- Musik: Suche, automatische Playlists (Top 30 Tage, Dauerbrenner, Lange nicht gehört, Neu entdeckt, Neuheiten, Genre-Mix, Feierabend)
- Neu: Releases der Künstler aus deinen Lieblingssongs, neue Podcast-Folgen, Discover Weekly und Release Radar wöchentlich gesichert
- Verlauf mit Podcast-Fortschritt und Weiterhören, Import des Spotify-Datenexports
- Statistik und Rückblick („Wrapped“) mit teilbarem Bild
- System: Pi-Werte, Einstellungen, NAS-Backup (SMB 2/3, monatlich), Protokoll, Version

### Netzwerk
- **DNS-Server für das Heimnetz** (dnsmasq): eigene Namen wie `spotify.home`, Werbeblocker mit HaGeZi/StevenBlack-Listen, Ausnahmen, Pause, Statistik pro Gerät, Anleitung für Fritz!Box

### Bekannte Einschränkungen
- Discover Weekly/Release Radar: Der automatische Abruf ist nur in der Simulation getestet; Spotify sperrt das direkte Auslesen dieser Playlists für neue Apps.
- Spotify erlaubt im Development Mode höchstens 5 Konten pro App und verlangt Premium.
- Die Webapp ist für das Heimnetz gedacht (HTTP, kein HTTPS).
