# Inklang – alle Funktionen im Detail

Die Kurzfassung steht im [README](../README.md), die Einrichtung in der [Installationsanleitung](INSTALLATION.md).

## Überblick

**Display (400×300, schwarz/weiß)**
- aktueller Song **oder Podcast-Folge** mit echtem Cover (für E-Ink gerastert), Fortschrittsbalken und den nächsten 3 Titeln
- Teil-Refresh ohne Flackern (V2-Displays), jede Minute aktualisiert
- **Sleep-Bildschirm** nach 5 Minuten ohne Musik: Uhrzeit, Hörzeit heute, Neuheiten-Hinweis, QR-Code zur Webapp
- **Nachtmodus** 22–8 Uhr: nur die Uhrzeit; **Wochen-Rückblick** am Sonntagnachmittag
- „Spotify-Pause“-Hinweis mit Uhrzeit, falls Spotify die App kurz sperrt

**Webapp fürs Handy**
- **Bühne**: Vollbild-Visualisierung des laufenden Songs mit sechs Darstellungen – **Ring** (Cover mit Frequenzring, Fortschritt und deinen Fakten zum Song: wie oft gehört, Platz im Monat, zum ersten Mal), **Röhren** (zwei leuchtende Pegelröhren nach dem Vorbild der Fosi-Visualizer), **Balken** (LED-Blöcke mit Spitzen-Kappe), **Säulen**, **Welle** (gespiegelte Leuchtlinien) und **Linie** (Punktmatrix). Eine Farbe für alle Darstellungen (oder „Cover“: Farben des Albums), Steuerung wie auf Jetzt, Vollbild hält den Bildschirm wach, Tasten 1–6/F/Leertaste/←→. **Live zur Musik** nur, wenn sie über den Pi-Lautsprecher läuft (der Pi misst das Klangspektrum, Spotify liefert dafür keine Daten mehr); sonst wählbare Muster (Atmen, Wellen, Puls, Funkeln, Ruhig)
- **Jetzt**: Play/Pause/Skip, Lautstärke, Zufall, Lautsprecher wechseln (Spotify Connect), Live-Bild des Displays
- **Musik**: Spotify durchsuchen und abspielen, automatische Playlists, deine Playlists
- **Neu**: neue Alben/Singles deiner Künstler, neue Podcast-Folgen, **Discover Weekly und Release Radar jede Woche gesichert**
- **Verlauf**: alles, was auf deinem Konto lief, Podcasts mit Weiterhören
- **Statistik und Rückblick**: Hörzeit pro Tag/Monat/Jahr, Vorhersage für den heutigen Tag, Top-Listen, Genres, Hörtyp, dein eigenes „Wrapped“ als Bild und Playlist
- **System**: Pi-Werte, Einstellungen, **Updates per Knopf**, Neustart/Herunterfahren, Protokoll, Spotify-Anfragen des Tages
- **Login** mit Rollen (Admin, Mitglied, Gast), automatisches Abmelden nach 30 Minuten ohne Bedienung

**Im Heimnetz**
- **Spotify-Lautsprecher** „Inklang“ über Spotify Soloist (offizieller Spotify-Client) und USB-Soundkarte
- **Backup aufs NAS**, monatlich oder per Knopf, weckt ein schlafendes NAS per **Wake on LAN**
- **DNS-Server** mit Werbeblocker, eigenen Namen wie `inklang.home` und Statistik pro Gerät
- **HTTPS** mit echtem Let's-Encrypt-Zertifikat, ohne offenen Port im Router

Songwechsel erscheinen beim Abspielen über den Pi sofort, sonst nach spätestens 30 Sekunden (und genau zum Songende).

## Webapp

Läuft automatisch mit: **http://inklang.local:8080** (Hostname aus der Installation), mit HTTPS unter deiner eigenen Adresse. Am Handy über „Zum Startbildschirm hinzufügen“ wie eine App ablegen.

- Lautsprecher-Liste = deine Spotify-Connect-Geräte. Antippen verschiebt die Wiedergabe dorthin.
- Einstellungen wirken sofort und werden in `settings.json` gespeichert (überschreiben `config.toml`).
- Beim ersten Öffnen legst du ein **Admin-Konto** an. Weitere Benutzer unter System → Benutzer.
- Die Webapp ist fürs Heimnetz gedacht: nicht per Portfreigabe ins Internet stellen.

### Stil: Papier oder Modern

Zwei Stile für die ganze Webapp, jeder hell, dunkel oder automatisch wie das Gerät:

- **Papier:** schlicht wie das E-Ink-Display, mit Linien und kantigen Formen.
- **Modern:** wie die Bühne, mit Glas-Karten, runden Knöpfen und Farbverläufen.

Jeder wählt unter **Konto → Darstellung** für sich selbst, die Wahl gilt auf allen eigenen Geräten. Den Standard für die Anmeldeseite und alle ohne eigene Wahl legt ein Admin unter System → Einstellungen → Webapp fest. Die Bühne macht mit: Im Stil Papier ist sie flach und ohne Leuchten, im Stil Modern hell oder dunkel. Auch Anmeldeseite, Update-Hinweis und Fehlerseite folgen dem Stil; nach dem Abmelden merkt sich der Browser dafür den zuletzt benutzten. Das E-Ink-Display ändert sich nicht.

### Benutzer & Rollen

| Rolle | Darf |
|---|---|
| **Admin** | alles, inklusive System, Updates, Backup, DNS, HTTPS und Benutzerverwaltung |
| **Mitglied** | steuern, Musik, Neu, Verlauf, Statistik, Rückblick, Playlist-Einstellungen |
| **Gast** | Jetzt-Seite ansehen und steuern, Musik suchen und abspielen |

- Angemeldet bleiben: 30 Tage pro Gerät, aber **nach 30 Minuten ohne Bedienung** wird abgemeldet (System → Einstellungen → Webapp, 0 = nie). Hintergrund-Aktualisierungen zählen nicht als Bedienung, Tippen und Scrollen schon.
- Nach 5 falschen Passwörtern in 10 Minuten ist die Adresse 5 Minuten gesperrt.
- Passwort ändern und „auf allen Geräten abmelden“ unter **Konto**. Ändert ein Admin ein Passwort, sind alle Geräte dieses Benutzers abgemeldet.
- **Admin-Passwort vergessen:** per SSH auf dem Pi `cd ~/spotify-eink && .venv/bin/python users.py passwd NAME` (auch `list`, `add NAME --role admin`, `delete NAME`).
- Passwörter werden nur als Hash (scrypt) in `users.json` gespeichert.

## Pi als Spotify-Lautsprecher

USB-Soundkarte über den OTG-Adapter an die Buchse „USB“ stecken, dann:

```bash
./setup_connect.sh
```

Das richtet [Spotify Soloist](https://developer.spotify.com/documentation/soloist) ein, den offiziellen Spotify-Client für Linux: PipeWire als Tonsystem, Soloist als Dienst unter deinem Benutzer, Ausgabe auf die USB-Soundkarte und eine wöchentliche Prüfung auf neue Versionen (Spotify lässt jede Version nach 90 Tagen ablaufen). Du brauchst dafür einen **Soloist-API-Key** aus dem Spotify-Developer-Dashboard; das Skript fragt einmal danach und speichert ihn nur für deinen Benutzer lesbar.

Danach in der Spotify-App das Gerät „Inklang“ wählen. Läuft Musik darüber, liest Inklang den Status direkt von Soloist: Songwechsel erscheinen sofort, und Spotifys Tageskontingent wird nicht belastet.

**Equalizer** unter System → Equalizer: 10 Bänder (31 Hz bis 16 kHz, ±12 dB), Voreinstellungen wie „Mehr Bass“, „Loudness“, „Stimme & Podcast“ oder „Kleine Lautsprecher“, Frequenzgang-Kurve. Änderungen hört man sofort, ohne Aussetzer. Die Grundlautstärke sinkt automatisch so weit, dass nichts übersteuert. `setup_connect.sh` richtet ihn mit ein (anfangs aus); bei bestehenden Installationen einmal „Equalizer einrichten“ tippen.

raspotify/librespot (früher hier verwendet) spielt bei vielen neueren Spotify-Konten nichts mehr ab („error audio key“). `setup_connect.sh` entfernt es automatisch.

## Verlauf & Statistik

Läuft automatisch mit, Seiten **Verlauf** und **Statistik** in der Webapp.

- **Mitschreiben:** Bei jeder Abfrage notiert der Pi, was auf deinem Spotify-Konto läuft, egal auf welchem Gerät, solange der Pi an ist. Ein Song zählt ab 30 s als gehört (wie bei Spotify), darunter als übersprungen. Unter 5 s wird nichts gespeichert.
- **Lücken:** Alle 30 Min holt der Pi zusätzlich Spotifys „Zuletzt gespielt“ (die letzten 50 Songs) und ergänzt, was lief, während er aus war. Podcasts liefert Spotify dort nicht.
- **Vergangenheit importieren:** spotify.com → Konto → Datenschutzeinstellungen → „Erweiterter Streamingverlauf“ anfordern. Die ZIP-Datei aus der Mail auf der Verlauf-Seite hochladen. Doppelte Einträge werden erkannt. Auch die einfachen „Kontodaten“ (letztes Jahr) gehen.
- **Genres:** kommen aus der Apple-Music-Suche (iTunes) und von Deezer (kostenlos, nur der Künstlername wird gesendet), Spotify nur als letzter Ersatz. Die feinen Genres werden zu Hauptgenres wie Hip-Hop, Rock oder Elektronik zusammengefasst (`genres.py`). Abschalten: `[history] online_genres = false`.
- **Tagesverlauf, Heute mit Vorhersage:** Oben in der Statistik zeigt eine Kurve, wie viel du heute pro Stunde gehört hast und wie der restliche Tag voraussichtlich verläuft. Dazu kommt die übliche Spanne als Fläche, umschaltbar auf „aufsummiert“. Die Vorhersage nimmt die letzten 7 Tage (jüngere zählen mehr) und denselben Wochentag der letzten zwei Wochen. Was heute schon gehört wurde, passt den Rest des Tages an, umso stärker, je später es ist. Ab drei Tagen Verlauf.
- **Tagesverlauf für den Zeitraum:** Wählst du Woche, Monat, Jahr oder Gesamt (oder blätterst zurück), zeigt dieselbe Kurve einen durchschnittlichen Tag in diesem Zeitraum: Hörminuten je Stunde, dazu Werktage und Wochenende als eigene Linien, Ø pro Tag und die stärksten zwei Stunden. Der laufende Tag zählt erst mit, wenn er vorbei ist. Über den Umschalter kommst du jederzeit zurück zu „Heute“.
- **Daten:** alles lokal in `history.db` (SQLite) und im NAS-Backup.

## Was das Display zeigt

| Situation | Bildschirm |
|---|---|
| Musik oder Podcast läuft | Titel, Cover, Fortschritt, Als Nächstes |
| 5 Min nichts gespielt | **Sleep**: große Uhrzeit, Datum, heute gehört, QR-Code zur Webapp, zuletzt gespielt |
| Sonntag 15–22 Uhr, keine Musik | **Deine Woche**: Hörzeit, Säulen Mo–So, Top-Song, -Künstler, -Genre, Entdeckungen |
| 22–8 Uhr | **Nachtmodus**: nur die Uhrzeit, ohne Flackern (ein Voll-Refresh pro Stunde gegen Geisterbilder) |
| Spotify sperrt kurz | **Spotify-Pause** mit der Uhrzeit, ab der es weitergeht |

Alle Zeiten, Tage und Schalter lassen sich in der Webapp unter **System → Einstellungen** ändern.

**Großes Panel (7,5" HD, 880 × 528):** Es hat keinen Teil-Refresh, jeder Bildwechsel dauert gut 20 Sekunden und flackert. Inklang zeichnet es deshalb nur bei Songwechsel, Pause und beim Wechsel des Modus neu, und erst wenn ein Song 3 Sekunden steht (Durchskippen löst nur einen Refresh aus). Die Ansichten zeigen darum nichts, was schnell veraltet:

| Situation | Bildschirm |
|---|---|
| Musik oder Podcast läuft | Cover, darunter das Wetter (heute und die nächsten drei Tage); Titel, Interpret, Album · Erscheinungsjahr · Länge, bis zu drei Kacheln („× gehört“, Platz im Monat, heute gehört …), die nächsten drei Songs; oben „seit HH:MM“. Rot als Akzent: Zahlen in den Kacheln, „Neu“, Nummern der Warteschlange, Höchstwerte, Sonne. Ohne eingestellten Ort bleibt das Cover groß wie bisher |
| Leerlauf | wie am 4,2"-Display: große Uhr, Datum, heute gehört, „Warte auf Musik …“, QR-Code, Neues und zuletzt gespielt – dazu Sonnenauf- und -untergang, das Wetter für heute und die nächsten vier Tage und unten rechts, ob Release Radar bzw. Discover Weekly gesichert wurde (bis zum nächsten Tag 12 Uhr; rot, wenn es nicht geklappt hat). Die Uhr wird alle 5 Minuten weitergestellt (`display.idle_redraw_minutes`), jedes Mal mit einem vollen Bildwechsel |
| Nachtruhe | Mond, „Gute Nacht“, bis wann das Display ruht, dazu das Wetter für morgen mit Sonnenaufgang (nach Mitternacht: für heute) |
| Deine Woche | Hörzeit, Säulen (bester Tag rot), Tops und Kennzahlen im großen Format, Zahlen in Rot |

Steuern lässt sich das in `config.toml` unter `[display]`: `redraw = "auto" | "track" | "minute"` und `redraw_delay` (Sekunden). Der Layout-Baukasten gilt vorerst nur für 400 × 300.

**Wetter:** Unter **System → Einstellungen → Wetter** einschalten, Ort eingeben, *Suchen*, den richtigen Treffer wählen und speichern. Die Daten kommen von [Open-Meteo](https://open-meteo.com) (kostenlos, ohne Konto). Inklang fragt höchstens einmal pro Stunde nach; neue Werte erscheinen mit dem nächsten Songwechsel, weil das große Panel nur dann neu zeichnet. Ohne Netz bleiben die letzten Werte bis zu 6 Stunden stehen.

**Rot:** Das 7,5"-Panel ist ein Dreifarb-Panel. „Jetzt läuft“ nutzt Rot sparsam für Zahlen und Symbole, kleine Schrift bleibt schwarz. Ein Bildwechsel dauert dadurch nicht länger, den roten Durchgang macht das Panel ohnehin.
Der QR-Code enthält `http://<IP-Adresse>:8080`, mit HTTPS die https-Adresse. Hat der Pi im Router eine feste IP, bleibt er gültig; sonst `public_url` in `config.toml` setzen.

## Layout: Vorlagen und Baukasten fürs Display

Tab **Layout** (nur Admins). Links die Vorlagen **Klassisch** (wie bisher), **Großes Cover**, **Nur Text**, **Minimal**, **Cover-Vollbild** und **Uhr + Song** sowie deine eigenen Layouts. Erst **Aufs Display** ändert, was das Display zeigt. Die Jetzt-Seite zeigt immer das aktive Layout.

- **Baukasten:** Vorlage mit „Kopie bearbeiten“ übernehmen oder „+ Neues Layout“. Bausteine ziehen, an den Ecken die Größe ändern, rastet auf 10 px ein (Alt: frei). Pfeiltasten, Entf, Strg+Z/Strg+Shift+Z, Strg+D, Strg+S.
- **Bausteine:** Kopfzeile, Cover (füllt jedes Seitenverhältnis), Titel, Interpret, Album, Fortschritt (Rahmen oder Linie), Zeiten, Als Nächstes, Uhr, Datum, „× gehört“, Hörzeit heute, Pausiert-Hinweis, QR-Code, freier Text, Linie, Fläche. Texte: Schriftgröße, fett, Zeilen, Ausrichtung, weiß auf schwarz, bei Überlänge kürzen oder kleiner machen.
- **Vorschau:** zeichnet der Pi selbst (gleiche Schrift und Rasterung wie auf dem Display), wahlweise mit dem laufenden Song oder Beispielen (langer Titel, Podcast, ohne Cover, pausiert).
- Eigene Layouts liegen in `layouts.json` (im Backup), lassen sich exportieren und importieren.

## Musik: Suche & automatische Playlists

- **Suche**: Songs, Künstler, Alben, Playlists und Podcasts. ▶ spielt sofort auf dem aktiven Gerät, ≡+ legt Songs/Folgen in die Warteschlange. (Spotify liefert für eigene Apps höchstens 10 Treffer pro Kategorie.)
- **Automatische Playlists** werden in deinem Spotify-Konto angelegt (privat) und täglich um 4 Uhr aktualisiert; fällt das in eine Spotify-Sperre, wird es danach nachgeholt:

| Playlist | Inhalt |
|---|---|
| Top · letzte 30 Tage | meistgehörte Songs der letzten 30 Tage |
| Dauerbrenner | meistgehörte Songs seit Beginn der Aufzeichnung |
| Lange nicht gehört | mind. 5× gehört, aber seit über 3 Monaten nicht mehr |
| Neu entdeckt | in den letzten 60 Tagen zum ersten Mal und mind. 2× gehört |
| Neuheiten | neue Songs deiner Künstler der letzten 30 Tage |
| Genre-Mix (optional) | Top-Songs deines meistgehörten Genres der letzten 90 Tage |
| Feierabend (optional) | was du abends 18–23 Uhr am meisten hörst |

Playlists mit zu wenig Daten werden erst angelegt, wenn genug zusammenkommt. Löschst du eine in Spotify, wird sie beim nächsten Durchlauf neu angelegt; abschalten in der Webapp stoppt das.

## Neu: neue Musik & neue Folgen

- **Neue Musik**: Alben, EPs und Singles der letzten 1/3/7/30/90 Tage (Standard: 3) von Künstlern aus deinen **Lieblingssongs**, denen du **folgst** und deinen **30 meistgehörten** Künstlern (jede Quelle abschaltbar). Antippen spielt ab, „Merken“ speichert das Album in deiner Bibliothek.
- **Neue Folgen** deiner abonnierten Podcasts mit Stand („bei 20:24“, „gehört“). ▶ macht bei angefangenen Folgen an der Stelle weiter.
- **Neu-Markierungen**: alles, was seit deinem letzten Besuch dazugekommen ist. Der Tab „Neu“ zeigt die Anzahl, der Sleep-Bildschirm eine Zeile „Neu für dich“.
- Weil Spotify nur ein Tageskontingent erlaubt, liest der Pi die Lieblingssongs alle 3 Tage, prüft jeden Künstler etwa einmal pro Woche und die Podcasts zweimal täglich. Beim ersten Start füllt sich die Seite deshalb über ein paar Stunden.

### Discover Weekly & Release Radar sichern

Spotify sperrt seit November 2024 für neue eigene Apps das **Auslesen** seiner Algorithmus-Playlists. Abspielen geht aber weiterhin, und darauf bauen zwei Wege auf:

1. **Automatisch** (Mo für Discover Weekly, Fr für Release Radar, ab 3:30 Uhr): Der Pi startet die Playlist kurz auf **seinem eigenen Lautsprecher** (Soloist, siehe oben), pausiert sofort, stellt ihn stumm, liest die Warteschlange und stellt danach den vorherigen Zustand wieder her. Das passiert **nur, wenn gerade nichts läuft**; sonst versucht er es stündlich wieder.
2. **Nebenbei**: Hörst du Discover Weekly oder Release Radar auf irgendeinem Gerät, merkt sich der Pi die Songs, auch ohne Pi-Lautsprecher.

**Einrichten** auf der Neu-Seite → „Für dich von Spotify“ → Einrichtung: in der Spotify-App bei beiden Playlists ⋯ → Teilen → Link kopieren und einfügen (die Links ändern sich nie). „Jede Woche als Playlist sichern“ ist optional – gesichert wird auch ohne, einzelne Wochen kannst du per Knopf als Playlist speichern.

## Spotify-Limit

Spotify gibt eigenen Apps ein Tageskontingent an Anfragen; ist es aufgebraucht, sperrt Spotify einzelne Funktionen für bis zu 24 Stunden. Inklang fragt deshalb sparsam (beim Abspielen alle 30 s und zum Songende, im Leerlauf alle 2 Min, nachts alle 5 Min, bei offener Webapp alle 10 s), drosselt Hintergrundaufgaben auf 20 Anfragen pro Stunde, erkennt Sperren, wartet sie nicht blind ab und fragt nur die gesperrte Funktion alle 10 Minuten vorsichtig nach. Spielt der Pi selbst, braucht Inklang Spotify für den Status gar nicht. Die System-Seite zeigt die Anfragen des Tages.

## HTTPS

Unter **System → HTTPS** (nur Admin). Echtes Let's-Encrypt-Zertifikat für eine Adresse wie `inklang.deinname.de`, **ohne offenen Port im Router**: Der Pi beweist über einen kurzen DNS-Eintrag beim Anbieter, dass ihm die Adresse gehört ([acme.sh](https://github.com/acmesh-official/acme.sh), wird automatisch geladen).

- Anbieter: **deSEC** mit eigener Domain (empfohlen; kostenlose `dedyn.io`-Adressen vergibt deSEC derzeit nicht), dynv6, ipv64, DuckDNS oder Cloudflare.
- Im Heimnetz zeigt die Adresse auf den Pi: automatisch, wenn der Pi dein DNS-Server ist; sonst setzt der Pi den öffentlichen Eintrag auf seine Heimnetz-IP (deSEC, DuckDNS), und in der Fritz!Box braucht es eine Ausnahme beim DNS-Rebind-Schutz – die Seite sagt Bescheid.
- Erneuerung automatisch etwa 30 Tage vor Ablauf, ohne Neustart. `http://Adresse` leitet auf https um, über die IP-Adresse bleibt `http://…:8080` erreichbar.

## Fernzugriff (Tailscale)

Unter **System → Fernzugriff** holt Inklang den Pi in dein [Tailscale](https://tailscale.com)-Netz. Dann erreichst du die Webapp auch unterwegs, nur von deinen eigenen Geräten und ohne offenen Port im Router.

- **Installieren per Knopf:** Tailscale kommt aus der offiziellen Paketquelle. Root braucht dafür nur ein kleines Hilfsprogramm (`tsctl.py`), das ausschließlich installieren und einrichten kann. Danach schaltet Inklang ohne root ein und aus.
- **Anmelden:** Nach dem Einschalten zeigt die Seite einen Link zur Tailscale-Anmeldung. Sie merkt von selbst, wenn es geklappt hat.
- **Adresse unterwegs:** `http://inklang:8080` (MagicDNS) oder die 100.x-Adresse. Die Seite zeigt beides.
- **HTTPS über Tailscale:** Ein Schalter richtet `tailscale serve` ein, dann läuft Inklang zusätzlich unter `https://inklang.<tailnet>.ts.net` mit Zertifikat. Muss im Tailnet einmal freigeschaltet werden, die Seite zeigt den Link.
- **Aus / Abmelden:** Der Schalter trennt nur (bleibt angemeldet). „Pi aus Tailscale abmelden“ entfernt ihn ganz.
- Tailscale übernimmt auf dem Pi keine DNS-Einstellung (`--accept-dns=false`), damit es den DNS-Server von Inklang nicht stört.

Schritt für Schritt: [Installationsanleitung, Abschnitt 13](INSTALLATION.md#13-optional-fernzugriff-mit-tailscale).

## DNS-Server

Unter **System → DNS** (nur Admin). Der Pi beantwortet dann die DNS-Anfragen deines Heimnetzes.

- **Eigene Namen**: `inklang.home` zeigt immer auf den Pi (Webapp unter `http://inklang.home:8080`), dazu beliebige weitere wie `nas.home → 192.168.178.20`. Namen aus dem Router (z. B. `nas.fritz.box`) funktionieren weiter. Die HTTPS-Adresse zeigt automatisch auf den Pi.
- **Werbeblocker**: HaGeZi Light/Normal/Pro oder StevenBlack, eigene Listen, „Immer erlauben“, 10 Minuten pausieren. Listen werden wöchentlich aktualisiert. Unterdomains werden mitgesperrt, 160.000 Einträge brauchen rund 15 MB Speicher.
- **Statistik** der letzten 24 Stunden: Anfragen, blockiert, Geräte, häufigste Domains; blockierte Domains mit einem Tipp erlauben.
- **Weiterleitung** an Quad9 (Standard), Cloudflare, Google oder eigene Server.
- **Im Router eintragen**: Die Seite erklärt zwei Varianten für die Fritz!Box. Variante A (ausfallsicher): Router fragt den Pi, mit öffentlichem DNS als Ersatz. Variante B: Router verteilt den Pi an alle Geräte, dafür Statistik pro Gerät.

![DNS-Seite](bilder/webapp-dns.png)

- Technik: dnsmasq; die Webapp erzeugt nur Dateien, übernommen werden sie von einem kleinen Hilfsprogramm (`dnsctl.py`, per sudo), das jede Zeile gegen eine Positivliste prüft.

## Rückblick

Woche, Monat oder Jahr, mit Pfeilen durchblätterbar: Minuten gehört, Hörtyp (z. B. „Nachteule & Entdecker“), Top-Song, Top-Künstler, Genres, Momente (erster Song, Dauerschleife, stärkster Tag, Serie) und Podcasts.
**Als Bild teilen** erzeugt ein 1080×1350-Bild, **Top 50 als Playlist speichern** legt eine Playlist „Rückblick 2026“ an.

## System, Updates & Backup

- **Werte**: CPU-Temperatur (mit 24-h-Verlauf), Last, Arbeitsspeicher, SD-Karte, WLAN, Stromversorgung (meldet Unterspannung), Pi-Lautsprecher, Verlauf, Spotify-Anfragen und -Sperren.
- **Equalizer** für den Pi-Lautsprecher (siehe oben).
- **Stabilität**: Hängt etwas, repariert sich der Pi selbst – ein **Wachhund** startet Inklang neu, wenn Hauptschleife oder Webapp hängen; der **WLAN-Wächter** prüft alle 30 Sekunden und verbindet das WLAN nach 30 s neu, startet nach 1,5 Min den Netzwerkdienst und nach 3 Min den WLAN-Treiber neu, wenn der Router nicht mehr antwortet; der **Hardware-Watchdog** startet den Pi neu, wenn er komplett steht. Eine **Blackbox** merkt sich jede Minute Arbeitsspeicher, Temperatur, Stromversorgung und WLAN: nach einem Ausfall zeigt die System-Seite, was zuletzt los war, und listet WLAN-Aussetzer (inkl. Hinweis auf eine WLAN-Nachtschaltung am Router).
- **WLAN-Qualität**: Unter System misst Inklang jede Minute Signalstärke, Datenrate und Paketverlust zum Router und zeigt den Verlauf der letzten 24 Stunden – mit Bewertung (sehr gut bis sehr schwach), Ausfällen der letzten 7 Tage und Tipps, wenn das Signal schwach ist, viele Pakete verloren gehen oder sich Ausfälle am Abend häufen. Gespeichert wird nur alle 10 Minuten (`cache/wlan.json`), um die SD-Karte zu schonen.
- **Software**: zeigt neue Versionen mit „Was ist neu?“, installiert per Knopf ohne SSH und setzt bei Fehlern automatisch zurück; „Vorherige Version wiederherstellen“ jederzeit. Ändert ein Update Systemteile, sagt die Seite, dass einmal `./update.sh` nötig ist.
- **Display und Pi** (Seite Jetzt, nur Admin): Display aus- und einschalten (bleibt weiß, der Verlauf zählt weiter), **eigenes Bild** dauerhaft zeigen (Bild auswählen, „Füllen“ oder „Ganz zeigen“; das letzte Bild bleibt gespeichert), App neu starten, Pi neu starten, herunterfahren.
- **Backup**: NAS-Adresse, Freigabe, Benutzer und Passwort eintragen, **Verbindung testen**, **Jetzt sichern**. SMB 2/3 (Synology, QNAP, Fritz!Box-NAS, Windows-Freigaben) oder ein eingehängter Ordner.
  - Inhalt: `history.db`, `config.toml`, `settings.json`, Benutzer, Spotify-Anmeldung, HTTPS-Zertifikat, Anleitung zum Wiederherstellen.
  - Automatisch einmal im Monat; war der Pi aus oder das NAS nicht erreichbar, wird es nachgeholt. Die letzten 12 Backups bleiben (einstellbar).
  - **Wake on LAN**: schläft das NAS, weckt der Pi es vorher und wartet, bis die Freigabe da ist. MAC-Adresse per Knopf ermitteln, „NAS aufwecken“ zum Testen.
  - Das NAS-Passwort steht in `settings.json` (nur für deinen Benutzer lesbar) und wird nie an den Browser geschickt.
- **Protokoll**: die letzten Log-Zeilen, auf Wunsch nur Warnungen.

## Testen ohne Pi

Am PC (Python ≥ 3.11, `pip install pillow spotipy flask qrcode smbprotocol websocket-client`):

```bash
python main.py --fake --preview live.png   # Webapp auf http://localhost:8080 (beim ersten Öffnen Admin anlegen), simulierte Wiedergabe, Demo-Verlauf und Demo-DNS
python main.py --demo music   --preview music.png
python main.py --demo podcast --preview podcast.png
python main.py --demo sleep   --preview sleep.png
```

Mehr in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Fehlersuche

Die ausführliche Tabelle steht in der [Installationsanleitung, Abschnitt 16](INSTALLATION.md#16-wenn-etwas-nicht-klappt). Die häufigsten Fälle:

| Problem | Lösung |
|---|---|
| Display bleibt leer, Webapp meldet „Display reagiert nicht“ | Kabel BUSY/RST, Schalter „Interface Config“ auf 0, Modell in `config.toml` (V1 vs. V2) |
| Bild verrauscht / Geisterbilder | `partial_refresh = false` |
| Bild steht auf dem Kopf | `rotate = 180` |
| `403` / „user may not be registered“ | App-Besitzer braucht Premium; eigenes Konto unter *User Management* der App eintragen |
| „Spotify-Pause – weiter um …“ | Tageskontingent aufgebraucht, abwarten; andere Apps im selben Entwicklerkonto abschalten |
| Webapp: „Fehlende Berechtigung“ | `.spotify_cache` löschen, `auth.py` neu ausführen |
| Pi-Lautsprecher spielt nicht | `./setup_connect.sh` (stellt auf Soloist um); Protokoll: `journalctl --user -u inklang-soloist -n 50` |
| Kein Ton oder sehr leise | `wpctl set-volume @DEFAULT_AUDIO_SINK@ 100%`; DAC mit eigenem Knopf (z. B. Fosi ZD3): am Gerät regeln, Eingang USB |
| Pi fällt aus dem WLAN | `install.sh` erneut ausführen (WLAN-Stromsparmodus aus); Netzteil prüfen |
| QR-Code führt ins Leere | Pi hat eine neue IP bekommen: im Router feste IP vergeben oder `public_url` setzen |
| Backup: „NAS ist nicht aufgewacht“ | Wake on LAN am NAS einschalten, MAC prüfen, NAS per Kabel anschließen |
| Admin-Passwort vergessen | per SSH `cd ~/spotify-eink && .venv/bin/python users.py passwd NAME` |
| DNS: „Startet nicht“ | `journalctl -u dnsmasq -n 30`; läuft schon ein anderer DNS-Dienst (z. B. Pi-hole) auf Port 53? |

## Dateien

```
spotify-eink/
├── main.py, auth.py, users.py   Startpunkte (Dienst, Spotify-Login, Benutzer per SSH)
├── inklang/                     der Python-Code (Tabelle unten)
├── web/                         Seiten, Styles (style.css = Inklang-Teile, modern.css = Ergänzungen für Modern), Icons
│   └── vendor/core-ui/          Design-Grundlage aus github.com/Ben-Zoe/core-ui (Variablen, Bausteine, Themes)
├── docs/                        Anleitung, Funktionen, Bilder
├── install.sh, update.sh        Installation und Update per SSH
├── setup_connect.sh             Pi als Spotify-Lautsprecher
├── soloist_run.sh, soloist_update.sh
├── spotify-eink.service         Autostart (systemd)
└── config.example.toml, requirements.txt, VERSION
```

Persönliche Daten liegen ebenfalls im Projektordner, aber nie im Repository: `config.toml`, `settings.json`, `users.json`, `history.db`, `cache/`, `acme/`.

| Datei in `inklang/` | Zweck |
|---|---|
| `main.py` | Start und Hauptschleife: Abfragen, Sleep-Logik, Refresh-Takt |
| `spotify_client.py` | Spotify Web API mit Kontingent-Schutz (Drosselung, Sperren je Funktion) |
| `soloist_client.py` | Status vom lokalen Spotify-Soloist-Lautsprecher (WebSocket) |
| `eq.py` | Equalizer für den Pi-Lautsprecher (PipeWire-Filter, live per `pw-cli`) |
| `viz.py` | Live-Klangdaten für die Bühne (PipeWire-Monitor → 64 Bänder, Pegel, Wellenform per SSE) |
| `layouts.py` | Display-Layouts: Vorlagen, Bausteine, Zeichnen, Speichern |
| `picture.py` | Eigenes Bild fürs Display (speichern, auf 400×300 rastern) |
| `health.py` | Wachhund für systemd und Blackbox (Vorfälle nach unerwarteten Neustarts, WLAN-Aussetzer) |
| `render.py` | Layout aller Bildschirme |
| `display.py` | Waveshare-Treiber, Teil-/Voll-Refresh, eigener Zeichen-Thread, PNG-Vorschau |
| `core.py` | Konfiguration, Einstellungen, gemeinsamer Zustand |
| `webapp.py` | Webapp (Flask): Jetzt, Musik, Neu, Verlauf, Statistik/Rückblick, System, DNS, HTTPS, Fernzugriff, Benutzer, Konto, Login |
| `history.py` | Mitschreiben, Lücken füllen, Import des Spotify-Datenexports |
| `stats.py` | Auswertungen für Verlauf & Statistik |
| `genres.py` | Hauptgenre-Zuordnung, Nachladen über Apple Music, Deezer, Spotify |
| `playlists.py` | Automatische Playlists |
| `releases.py` | Neuheiten: Bibliothek lesen, Künstler prüfen, neue Podcast-Folgen |
| `mixes.py` | Discover Weekly & Release Radar wöchentlich sichern |
| `users.py` | Benutzer, Rollen, Passwörter (Kommandozeile: `users.py` im Projektordner) |
| `dns.py`, `dnsctl.py` | DNS-Server: Konfiguration, Blocklisten, Statistik; Root-Hilfsprogramm mit Positivliste |
| `tailscale.py`, `tsctl.py` | Fernzugriff über Tailscale; Root-Hilfsprogramm nur für Installation und Einrichtung |
| `backup.py` | Backup auf NAS (SMB) oder Ordner, Wake on LAN |
| `tls.py` | HTTPS: Zertifikat über acme.sh (DNS-Nachweis), Erneuerung |
| `updater.py` | Updates per Knopf mit automatischem Zurücksetzen |
| `scheduler.py` | Zeitplaner: Playlists, Discover Weekly, Backup, Zertifikat, Temperatur-Verlauf |
| `sysinfo.py` | Systemwerte des Pi |
| `fake_spotify.py` | Simulierte Wiedergabe für `--fake` |
| `auth.py` | Einmaliger Spotify-Login ohne Browser (Start: `auth.py` im Projektordner) |

## Mitwirkende

| | Wer | Beitrag |
|---|---|---|
| <img src="https://github.com/Ben-Zoe.png" width="40" alt=""> | [**Ben-Zoe**](https://github.com/Ben-Zoe) | Idee, Anforderungen, Hardware, Tests |
| <img src="https://github.com/anthropics.png" width="40" alt=""> | **Claude** (Anthropic) | Code, Design der Webapp, Dokumentation |
