#!/usr/bin/env python3
"""Spotify -> Waveshare 4.2" E-Ink, mit Webapp.

  python main.py                       # normaler Betrieb (Display + Webapp auf Port 8080)
  python main.py --preview out.png     # PNG statt Display (zum Testen am PC)
  python main.py --fake --preview x.png  # ohne Spotify-Konto: simulierte Wiedergabe
  python main.py --demo music          # Demo-Bild aufs Display (Verkabelung testen)
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "lib"))  # waveshare_epd liegt in ./lib

from .model import NowPlaying, QueueItem  # noqa: E402
from . import layouts  # noqa: E402
from . import picture  # noqa: E402
from . import render  # noqa: E402
from . import render_hd  # noqa: E402
from .core import RING, Shared, count_refresh, is_night, is_weekly_time, load_config, present, webapp_url  # noqa: E402
from .stats import weekly_recap  # noqa: E402

log = logging.getLogger("spotify-eink")

# ------------------------------------------------------------------- Demo-Daten
def demo_state(name: str) -> NowPlaying | None:
    if name == "podcast":
        return NowPlaying("episode", "demo-ep", "Folge 214: Warum E-Ink-Displays so entspannt sind",
                          "Technik für Feierabend", "", 23 * 60_000, 68 * 60_000, True, "Küche",
                          queue=[QueueItem("Folge 215: Raspberry Pi im Alltag", "Technik für Feierabend", "episode"),
                                 QueueItem("Bohemian Rhapsody", "Queen")])
    if name in ("music", "paused"):
        return NowPlaying("track", "demo", "Das Beste was es gibt auf der ganzen Welt",
                          "Beispiel-Band feat. Gastsängerin", "Ein ganz langer Albumtitel (Deluxe Edition)",
                          83_000, 225_000, name == "music", "Wohnzimmer",
                          queue=[QueueItem("Nächster Song", "Interpret A"),
                                 QueueItem("Ein Lied mit sehr, sehr langem Titel, der abgeschnitten wird", "Interpret B"),
                                 QueueItem("Dritter Titel", "Interpret C, Interpret D")])
    return None


# ---------------------------------------------------------------- Hauptschleife
class TlsOnHttpFilter(logging.Filter):
    """Browser, die zuerst https probieren, schicken einen TLS-Handshake an den http-Port.

    werkzeug meldet das als ERROR "code 400, message Bad request version ('\\x00…')". Das ist harmlos –
    der Browser fällt danach auf http zurück. Statt eines Fehlers bei jedem Aufruf: einmal am Tag
    pro Gerät ein freundlicher Hinweis.
    """

    def __init__(self):
        super().__init__()
        self.seen: dict[str, str] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if "code 400, message Bad request" not in msg and "Bad HTTP/0.9 request type" not in msg:
            return True
        if "\\x" not in msg:              # lesbarer Text = echter Fehler, zeigen
            return True
        ip, day = msg.split(" ", 1)[0], time.strftime("%Y-%m-%d")
        if self.seen.get(ip) != day:
            self.seen[ip] = day
            log.info("%s versucht https auf dem http-Port (Browser probiert zuerst verschlüsselt) – harmlos, "
                     "fällt auf http zurück. Mit HTTPS unter System → HTTPS verschwindet das.", ip)
        return False


class FirstTrackPreviousFilter(logging.Filter):
    """spotipy meldet „Zurück“ beim ersten Song als ERROR; Inklang springt dann an den Songanfang."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not ("player/previous" in msg and "Restriction violated" in msg)


class _Stop(BaseException):
    """SIGTERM (systemctl stop/restart). BaseException, damit es nicht im
    "except Exception" der Hauptschleife hängen bleibt und ignoriert wird."""


def _on_signal(*_):
    raise _Stop


def web_open(shared: Shared) -> bool:
    """Schaut gerade jemand in die Webapp? (Seite fragt alle paar Sekunden /api/state ab)"""
    return time.time() - shared.web_seen < 90


def next_wait(pb, shared: Shared, b: dict) -> float:
    """Wie lange bis zur nächsten Spotify-Abfrage.

    Spotify zählt im Development Mode jede Anfrage gegen ein Tageskontingent. Darum:
    beim Abspielen alle poll_seconds (und genau zum Songende), im Leerlauf selten,
    schneller nur, wenn jemand die Webapp offen hat.
    """
    idle = b.get("idle_poll_seconds", 120)
    if pb is not None and pb.is_playing:
        w = b["poll_seconds"]
        if pb.duration_ms:
            w = min(w, max(3.0, (pb.duration_ms - pb.progress_ms) / 1000 + 1.5))
    elif shared.mode == "night":
        w = max(idle, 300)     # nachts reicht alle 5 Minuten
    elif shared.mode in ("sleep", "weekly"):
        w = idle
    else:
        w = min(30, idle)      # pausiert: bald weiter oder bald Sleep
    if web_open(shared):
        w = min(w, 10)
    return w


def run(shared: Shared, sp, disp, clock=datetime.now) -> None:
    cfg = shared.cfg
    last_active = -1e9           # Beim Start gilt: "lange nichts gespielt"
    last_active_wall = None
    last_title = None
    last_key = None
    last_render = 0.0
    idle_key = None
    errors = 0
    tracker = shared.tracker
    next_backfill = 0.0
    recap_cache: tuple[float, dict | None] = (0.0, None)
    queue_for, queue_at = None, 0.0
    wait = 30.0
    pending_key, pending_since = None, 0.0     # Songwechsel abwarten (Durchskippen)
    hd = getattr(disp, "size", (400, 300))[0] >= 800
    RR = render_hd if hd else render           # große Panels: eigene Ansichten

    while True:
        if shared.health:
            shared.health.beat()
        try:
            b = cfg["behaviour"]     # jedes Mal neu lesen -> Webapp-Änderungen wirken sofort
            poll, refresh = b["poll_seconds"], b["refresh_seconds"]
            sleep_after = b["sleep_after_minutes"] * 60
            if hasattr(disp, "apply"):
                disp.apply(cfg)
            render.COVER_STYLE["style"] = b.get("cover_style", "atkinson")
            redraw, shared.force_redraw = shared.force_redraw, False
            t = time.monotonic()
            now = clock()
            # Wann neu zeichnen: "minute" = auch für Fortschritt/Uhr, "track" = nur bei Songwechsel und Pause.
            # "auto": Panels ohne Teil-Refresh (jeder Wechsel flackert lange) nur bei Songwechsel.
            mode_cfg = cfg["display"].get("redraw", "auto")
            track_only = mode_cfg == "track" or (mode_cfg == "auto" and not getattr(disp, "partial_ok", True))
            settle = float(cfg["display"].get("redraw_delay", 3))
            idle_every = max(1, int(cfg["display"].get("idle_redraw_minutes", 5)))   # Leerlauf-Uhr, große Panels

            try:
                # Läuft die Musik über den Pi (Soloist), kommt der Status kostenlos von dort
                solo = shared.soloist
                pb = solo.now_playing() if solo else None
                local = pb is not None
                if not local:
                    pb = sp.playback()
                errors, shared.error, shared.last_ok, shared.limited_until = 0, "", time.time(), 0.0
            except Exception as e:
                until = getattr(e, "until", None)
                if until:   # Spotify-Kontingent aufgebraucht: nicht weiter anfragen, ruhig warten
                    shared.error, shared.limited_until = str(e), until
                    if (shared.mode != "limit" or redraw) and cfg["display"].get("enabled", True) \
                            and shared.mode != "picture":
                        present(shared, disp, RR.render_message(
                            "Spotify-Pause", "Zu viele Anfragen an Spotify. Weiter um "
                            + time.strftime("%H:%M", time.localtime(until)) + " Uhr."), force_full=True)
                        disp.sleep()
                        shared.mode = "limit"
                    shared.wake.wait(min(600, max(5, until - time.time())))
                    shared.wake.clear()
                    continue
                errors += 1
                shared.error = str(e)
                log.warning("Spotify-Abfrage fehlgeschlagen (%d): %s", errors, e)
                if errors == 10 and shared.mode not in ("sleep", "night", "weekly", "off", "picture"):
                    present(shared, disp, RR.render_message(
                        "Keine Verbindung", "Spotify ist gerade nicht erreichbar. Neuer Versuch läuft …"))
                    disp.sleep()
                    shared.mode = "error"
                shared.wake.wait(poll)
                shared.wake.clear()
                continue

            shared.playback, shared.playback_time = pb, time.time()
            if tracker:
                try:
                    tracker.poll = max(poll, int(wait))
                    tracker.update(pb)
                    if shared.mixes:
                        shared.mixes.record(pb)          # Discover Weekly / Release Radar nebenbei mitschreiben
                    if t >= next_backfill:   # Lücken füllen (Pi war aus) – alle 30 Min
                        next_backfill = t + 1800
                        shared.history.backfill_recent(sp.recently_played())
                except requests.RequestException as e:   # Netz-Wackler: kein Traceback, in 5 Min nochmal
                    next_backfill = min(next_backfill, t + 300)
                    log.warning("Verlauf: Spotify nicht erreichbar (%s), neuer Versuch in 5 Min", type(e).__name__)
                except Exception:
                    log.exception("Verlauf konnte nicht geschrieben werden")
            if pb and pb.is_playing:
                last_active, last_active_wall = t, time.time()
                last_title = pb.title
            idle = (t - last_active) >= sleep_after and (pb is None or not pb.is_playing)
            # Uhr-Bildschirme: jede Minute neu (Teil-Refresh); ohne Teil-Refresh nur alle 10 Min.
            # Große Panels zeigen keine laufende Uhr: dann nur einmal am Tag (bzw. beim Moduswechsel)
            step = 60 if getattr(disp, "partial_ok", True) else 600
            tick = now.date().isoformat() if hd and track_only else int(now.timestamp() // step)

            if not cfg["display"].get("enabled", True):
                # Display aus (Jetzt-Seite): einmal weiß, dann schlafen; Verlauf läuft weiter
                if shared.mode != "off" or redraw:
                    log.info("Display ausgeschaltet")
                    present(shared, disp, RR.render_blank(), force_full=True, quiet=True)
                    disp.sleep()
                    shared.mode, idle_key, last_key = "off", None, None
            elif cfg["display"].get("picture") and picture.exists():
                # Eigenes Bild (Jetzt-Seite): einmal zeichnen, dann bis zur nächsten Änderung stehen lassen
                key = ("picture", picture.stamp())
                if key != idle_key or redraw:
                    img = picture.load()
                    if img is not None:
                        if shared.mode != "picture":
                            log.info("Eigenes Bild auf dem Display")
                        present(shared, disp, img, force_full=True, quiet=True)
                        disp.sleep()
                        idle_key, last_key, shared.mode = key, None, "picture"
            elif is_night(cfg, now):
                music = ((pb.title, pb.subtitle) if pb and pb.is_playing and cfg["night"]["show_music"] else None)
                key = ("night", tick, music)
                if key != idle_key or redraw:
                    if shared.mode != "night":
                        log.info("Nachtmodus")
                    night_img = (render_hd.render_night(now, music, cfg["night"].get("end"),
                                                        shared.weather.get() if shared.weather else None) if hd
                                 else render.render_night(now, music))
                    present(shared, disp, night_img,
                            force_full=redraw or shared.mode != "night", quiet=True)
                    idle_key, shared.mode = key, "night"
            elif idle:
                kind = "weekly" if is_weekly_time(cfg, now) and shared.stats else "sleep"
                key = (kind, tick)
                if hd and track_only and kind == "sleep":     # große Uhr: alle paar Minuten weiterstellen
                    key = (kind, int(now.timestamp() // (60 * idle_every)))
                if key != idle_key or redraw:
                    if kind != shared.mode:
                        log.info("Leerlauf: %s", "Wochen-Rückblick" if kind == "weekly" else "Sleep")
                    if kind == "weekly":
                        if time.time() - recap_cache[0] > 600 or redraw or shared.mode != "weekly":
                            recap_cache = (time.time(), weekly_recap(shared.stats))
                        img = RR.render_weekly(recap_cache[1], now)
                    else:
                        qr = webapp_url(cfg) if b.get("show_qr") and cfg["web"]["enabled"] else None
                        news = None
                        if shared.releases and cfg["releases"]["enabled"]:
                            try:
                                news = shared.releases.unseen()
                            except Exception:
                                news = None
                        today = shared.history.today_ms() if shared.history else None
                        if hd:
                            wx = shared.weather.get() if shared.weather is not None else None
                            mx = None
                            if shared.mixes:
                                try:
                                    mx = shared.mixes.status(now)
                                except Exception:
                                    log.exception("Status der Mix-Sicherung")
                            img = render_hd.render_sleep(last_title, last_active_wall, today, qr, now, news, wx, mx)
                        else:
                            img = render.render_sleep(last_title, last_active_wall, today, qr, now, news)
                    present(shared, disp, img, force_full=redraw or shared.mode != kind)
                    idle_key, shared.mode = key, kind
            elif pb is not None:
                key = (pb.item_id, pb.is_playing, pb.device)
                changed = key != last_key or shared.mode != "playing"
                due = changed or redraw or (not track_only and (t - last_render) >= refresh)
                # Songwechsel/Pause erst zeichnen, wenn er ein paar Sekunden steht: wer durchskippt,
                # bekommt nicht für jeden übersprungenen Song einen langen Refresh
                if not changed:
                    pending_key = None                   # Wechsel wieder zurückgenommen
                elif not redraw and settle > 0 and shared.mode == "playing":
                    if key != pending_key:
                        pending_key, pending_since = key, t
                    if t - pending_since < settle:
                        due = False
                if due:
                    pending_key = None
                    # Warteschlange nur bei Songwechsel neu holen (spart Anfragen), bei offener Webapp jede Minute
                    if local:
                        shared.queue = solo.queue(b["queue_length"])
                    elif pb.item_id != queue_for or redraw or (web_open(shared) and t - queue_at >= 60):
                        shared.queue = sp.queue(b["queue_length"])
                        queue_for, queue_at = pb.item_id, t
                    pb.queue = shared.queue
                    if hd:
                        if pb.kind == "track" and not pb.year and pb.item_id:
                            pb.year = track_year(sp, pb.item_id)
                        ex = layouts.extras(shared, pb)
                        ex["weather"] = shared.weather.get() if shared.weather is not None else None
                        img = render_hd.render_now_playing(pb, ex, b["show_cover"])
                    else:
                        img = layouts.render(cfg["display"].get("layout", layouts.CLASSIC), shared.layouts, pb,
                                             layouts.extras(shared, pb), b["show_cover"])
                    new_item = pb.item_id != (last_key or (None,))[0]
                    present(shared, disp, img, force_full=new_item or redraw or shared.mode != "playing")
                    log.info("%s: %s – %s (%s/%s)", "▶" if pb.is_playing else "❚❚", pb.title, pb.subtitle,
                             render.fmt_ms(pb.progress_ms), render.fmt_ms(pb.duration_ms))
                    last_key, last_render, shared.mode, idle_key = key, t, "playing", None
            # pb is None, aber noch in der Frist: Bild stehen lassen
            wait = 5 if local else next_wait(pb, shared, b)      # lokal kostet nichts, Ereignisse wecken sofort
            if pending_key is not None:                          # gleich nachsehen, ob der Wechsel steht
                wait = min(wait, max(0.5, settle - (t - pending_since) + 0.2))

        except Exception:
            # Ein unerwarteter Fehler darf die Schleife nie beenden – sonst friert alles ein
            log.exception("Fehler in der Hauptschleife")
            wait = 15

        shared.wake.wait(wait)
        shared.wake.clear()


def demo_week() -> dict:
    return dict(week=datetime.now().isocalendar()[1], ms=67_200_000, plays=312, unique=141, skip_rate=0.11,
                delta=0.12, days=list(zip(["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
                                          [9e6, 12e6, 7e6, 11e6, 8e6, 13e6, 7.2e6])),
                top_track="Feuer über uns – Nordlicht Kollektiv (14×)", top_artist="Nordlicht Kollektiv (3,2 Std)",
                top_genre="Indie & Alternative (26 %)", discoveries="9 Songs zum ersten Mal gehört")


_YEARS: dict[str, str] = {}


def track_year(sp, track_id: str) -> str:
    """Erscheinungsjahr nachschlagen, wenn die Wiedergabe es nicht mitliefert (Pi-Lautsprecher)."""
    if track_id not in _YEARS:
        try:
            _YEARS[track_id] = sp.track_year(track_id) if hasattr(sp, "track_year") else ""
        except Exception as e:
            log.debug("Erscheinungsjahr nicht abrufbar: %s", e)
            return ""
        if len(_YEARS) > 500:
            _YEARS.clear()
    return _YEARS[track_id]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(APP_DIR / "config.toml"))
    ap.add_argument("--preview", metavar="PNG", help="PNG schreiben statt Display ansteuern")
    ap.add_argument("--fake", action="store_true", help="Simuliertes Spotify (zum Ausprobieren ohne Konto)")
    ap.add_argument("--no-web", action="store_true", help="Webapp nicht starten")
    ap.add_argument("--hd", action="store_true", help="mit --preview: großes Panel (880×528) nachbilden")
    ap.add_argument("--demo", choices=["music", "podcast", "paused", "sleep", "night", "weekly", "error"],
                    help="Ein Demo-Bild anzeigen und beenden (ohne Spotify)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("werkzeug").addFilter(TlsOnHttpFilter())
    logging.getLogger("spotipy.client").addFilter(FirstTrackPreviousFilter())
    logging.getLogger("smbprotocol").setLevel(logging.WARNING)
    logging.getLogger().addHandler(RING)
    from .core import version
    log.info("Inklang %s startet", version())
    if not args.demo:
        from .migrate import apply_pending
        try:
            apply_pending(APP_DIR)          # Umzug von einem anderen Gerät: Dateien einsetzen, bevor etwas sie öffnet
        except Exception:
            log.exception("Umzug konnte nicht übernommen werden")
    cfg = load_config(Path(args.config))

    if args.preview:
        from .display import PreviewDisplay
        disp = PreviewDisplay(args.preview, (880, 528) if args.hd else (400, 300))
    else:
        from .display import open_display
        disp = open_display(cfg)

    signal.signal(signal.SIGTERM, _on_signal)
    shared = Shared(cfg)
    try:
        if args.demo:
            hd_demo = getattr(disp, "size", (400, 300))[0] >= 800
            if hd_demo and args.demo in ("sleep", "night", "music", "podcast", "paused", "weekly"):
                from .weather import DemoWeather
                wx = DemoWeather(cfg).get(wait=True)
                if args.demo == "sleep":
                    img = render_hd.render_sleep("Das Beste was es gibt", time.time() - 300, 8_040_000,
                                                 webapp_url(cfg) if cfg["behaviour"]["show_qr"] else None,
                                                 news=(3, 2), wx=wx, mixes=[("✓ Release Radar gesichert (30 Songs)", True)])
                elif args.demo == "night":
                    img = render_hd.render_night(until=cfg["night"].get("end"), wx=wx)
                elif args.demo == "weekly":
                    img = render_hd.render_weekly(demo_week())
                else:
                    np_ = demo_state(args.demo)
                    np_.year = "2019"
                    img = render_hd.render_now_playing(np_, {"weather": wx, "facts": {"plays": 12, "rank": 3,
                                                       "month": "Dezember"}}, cfg["behaviour"]["show_cover"])
            elif args.demo == "sleep":
                img = render.render_sleep("Das Beste was es gibt", time.time() - 300, 8_040_000,
                                          webapp_url(cfg) if cfg["behaviour"]["show_qr"] else None, news=(3, 2))
            elif args.demo == "night":
                img = render.render_night()
            elif args.demo == "weekly":
                img = render.render_weekly(demo_week())
            elif args.demo == "error":
                img = render.render_message("Keine Verbindung", "Spotify ist gerade nicht erreichbar. Neuer Versuch läuft …")
            else:
                img = render.render_now_playing(demo_state(args.demo), cfg["behaviour"]["show_cover"])
            disp.show(img, force_full=True)
            return

        from .health import Health
        w = cfg["web"]
        web_url = None
        if w["enabled"] and not args.no_web:
            host = "127.0.0.1" if w["host"] in ("0.0.0.0", "::", "") else w["host"]
            web_url = f"http://{host}:{int(w['port'])}/healthz"
        shared.health = Health(shared, APP_DIR / "cache", web_url)
        shared.health.start()

        if args.fake:
            from .fake_spotify import FakeSpotify
            sp = FakeSpotify()
        else:
            if not cfg["spotify"].get("client_id"):
                disp.show(render.render_message("Nicht eingerichtet",
                                                "Bitte config.toml ausfüllen und auth.py ausführen."))
                sys.exit("config.toml: client_id fehlt")
            from .spotify_client import SpotifyClient
            sp = SpotifyClient(cfg)

        if cfg["history"]["enabled"]:
            from .genres import Enricher
            from .history import History, Tracker
            from .stats import Stats
            db = APP_DIR / ("history-demo.db" if args.fake else cfg["history"]["file"])
            shared.history = History(db)
            if args.fake:
                from .fake_spotify import seed_history
                seed_history(shared.history)
            shared.tracker = Tracker(shared.history, cfg["behaviour"]["poll_seconds"])
            shared.stats = Stats(shared.history)
            from .genres import WEB_LOOKUPS
            h = cfg["history"]       # „musicbrainz“ ist der alte Name des Schalters
            online = not args.fake and h.get("online_genres", h.get("musicbrainz", True))
            shared.enricher = Enricher(shared.history, sp, web_lookups=WEB_LOOKUPS if online else ())
            shared.enricher.start()
            from .backup import Backup
            from .playlists import AutoPlaylists
            shared.playlists = AutoPlaylists(shared.history, shared.stats, sp, cfg)
            shared.backup = Backup(cfg, shared.history, APP_DIR)
            from .releases import ReleaseWatcher
            shared.releases = ReleaseWatcher(shared.history, sp, cfg, interval=0.3 if args.fake else 4.0)
            shared.releases.start()
            from .mixes import Mixes
            if args.fake and not cfg["mixes"]["dw_url"]:      # Demo: erfundene Playlist-Links
                cfg["mixes"].update(dw_url="spotify:playlist:37i9dQZEVXcDEMOdiscover", rr_url="spotify:playlist:37i9dQZEVXbDEMOradar")
            shared.mixes = Mixes(shared.history, sp, cfg)
            from . import dns
            if args.fake:
                cfg["dns"]["enabled"] = True
                shared.dns = dns.DemoDns(cfg, shared.history)
                shared.dns.seed()
            else:
                shared.dns = dns.DnsManager(cfg, shared.history, port=int(cfg["dns"].get("port", 53)))
            shared.dns.start()

        shared.sp = sp
        if not args.fake:
            from .soloist_client import Soloist
            def recover(name: str) -> bool:
                """Wiedergabe per Web API auf den Soloist-Lautsprecher zurückholen."""
                want = (name or "Inklang").casefold()
                dev = next((d for d in sp.devices() if d.name.casefold() == want), None)
                if not dev:
                    log.warning("Lautsprecher „%s“ nicht in der Geräteliste – nicht zurückgeholt", name or "Inklang")
                    return False
                if not dev.is_active:
                    sp.transfer(dev.id, play=True)
                return True
            shared.soloist = Soloist(on_change=shared.wake.set, on_recover=recover)
            shared.soloist.start()
            if shared.mixes:
                shared.mixes.soloist = shared.soloist   # Pi-Lautsprecher bei Bedarf aufwecken
        shared.layouts = layouts.Store()
        from .eq import Equalizer
        shared.eq = Equalizer(cfg)
        from .viz import Visualizer
        shared.viz = Visualizer(shared)
        from .tls import Tls
        shared.tls = Tls(cfg, APP_DIR)
        from . import weather
        shared.weather = (weather.DemoWeather if args.fake else weather.Weather)(
            cfg, on_first=lambda: shared.poke(redraw=True))
        shared.weather.get()                      # erster Abruf im Hintergrund
        from . import tailscale
        shared.tailscale = (tailscale.DemoTailscale if args.fake else tailscale.Tailscale)(int(cfg["web"]["port"]))
        from .updater import Updater
        # Demo: echte Prüfung gegen GitHub, aber nie selbst neu starten
        shared.updater = Updater(APP_DIR, restart=(lambda: log.info("Demo: Neustart nach Update übersprungen"))
                                 if args.fake else None)
        shared.updater.start()
        from .wlan import WlanLog
        (APP_DIR / "cache").mkdir(exist_ok=True)
        shared.wlan = WlanLog(APP_DIR / "cache" / "wlan.json", demo=args.fake)
        from .scheduler import Scheduler
        shared.scheduler = Scheduler(shared)
        shared.scheduler.start()

        # Ab hier zeichnet ein eigener Thread: ein langsames oder hängendes Display
        # darf die Spotify-Abfrage (und damit die Webapp) nie aufhalten.
        from .display import AsyncDisplay
        disp = AsyncDisplay(disp, on_done=lambda kind: count_refresh(shared, kind))
        shared.display = disp

        if cfg["web"]["enabled"] and not args.no_web:
            from .webapp import start_web
            start_web(shared, sp, cfg["web"]["host"], int(cfg["web"]["port"]))
        run(shared, sp, disp)
    except (KeyboardInterrupt, _Stop):
        log.info("Beende …")
        if shared.health:
            shared.health.stop_clean()
        # Notbremse: hängt irgendetwas beim Aufräumen (Display, Netz), nach 15 s hart beenden,
        # statt systemd 90 s warten zu lassen
        import os
        bremse = threading.Timer(15, lambda: (log.warning("Aufräumen hängt – beende sofort"), os._exit(0)))
        bremse.daemon = True      # darf das normale Beenden selbst nicht aufhalten
        bremse.start()
    finally:
        if shared.tracker:
            shared.tracker.flush()
        disp.close()


if __name__ == "__main__":
    main()
