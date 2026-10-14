# Änderungen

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
