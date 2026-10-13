"""Webapp im Heimnetz: http://<pi>.local:8080

Steuerung, Spotify-Connect-Geräte, Einstellungen und Live-Vorschau des Displays.
Läuft als Thread im selben Prozess wie die Display-Schleife.
"""
from __future__ import annotations

import logging
import tempfile
import threading
import time
from dataclasses import asdict
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file, send_from_directory

import core

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent / "web"


def _error_message(e: Exception) -> tuple[str, int]:
    status = getattr(e, "http_status", 500) or 500
    msg = getattr(e, "msg", None) or str(e)
    if status == 401 or "scope" in msg.lower() or "Insufficient client scope" in msg:
        return "Fehlende Berechtigung – bitte auth.py einmal neu ausführen.", 403
    if status == 403:
        return "Spotify lehnt ab (Premium nötig oder Aktion auf diesem Gerät nicht möglich).", 403
    if status == 404:
        return "Kein aktives Gerät – starte die Wiedergabe oder wähle ein Gerät.", 404
    return msg, status if 400 <= status < 600 else 500


def create_app(shared: core.Shared, sp) -> Flask:
    app = Flask(__name__, static_folder=str(WEB_DIR), static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024   # Spotify-Datenexport kann groß sein

    @app.get("/")
    def index():
        return send_file(WEB_DIR / "index.html")

    @app.get("/verlauf")
    def page_history():
        return send_file(WEB_DIR / "verlauf.html")

    @app.get("/statistik")
    def page_stats():
        return send_file(WEB_DIR / "statistik.html")

    @app.get("/musik")
    def page_music():
        return send_file(WEB_DIR / "musik.html")

    @app.get("/rueckblick")
    def page_wrapped():
        return send_file(WEB_DIR / "rueckblick.html")

    @app.get("/system")
    def page_system():
        return send_file(WEB_DIR / "system.html")

    @app.get("/neu")
    def page_new():
        return send_file(WEB_DIR / "neu.html")

    @app.get("/demo-cover/<name>")
    def demo_cover(name):
        from fake_spotify import DEMO_COVER_DIR      # nur im Demo-Modus vorhanden
        return send_from_directory(DEMO_COVER_DIR, name, max_age=86400)

    def need_history():
        if not shared.stats:
            return jsonify(error="Verlauf ist in config.toml abgeschaltet ([history] enabled = false)."), 404
        return None

    @app.get("/display.png")
    def display_png():
        if not shared.png:
            return Response(status=204)
        return Response(shared.png, mimetype="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/state")
    def state():
        pb = shared.playback
        data = None
        if pb:
            data = asdict(pb)
            # Fortschritt seit der letzten Abfrage hochrechnen
            if pb.is_playing:
                data["progress_ms"] = min(pb.duration_ms or 0, pb.progress_ms +
                                          int((time.time() - shared.playback_time) * 1000))
            data["queue"] = [asdict(q) for q in shared.queue]
        return jsonify(mode=shared.mode, playback=data, error=shared.error,
                       image_time=shared.image_time, server_time=time.time())

    @app.post("/api/control")
    def control():
        body = request.get_json(silent=True) or {}
        action = body.get("action")
        try:
            if action == "play":
                sp.play()
            elif action == "pause":
                sp.pause()
            elif action == "next":
                sp.next()
            elif action == "previous":
                sp.previous()
            elif action == "volume":
                sp.volume(int(body.get("value", 50)))
            elif action == "shuffle":
                sp.shuffle(bool(body.get("value")))
            else:
                return jsonify(error="Unbekannte Aktion"), 400
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status
        # Spotify braucht einen Moment, dann Display-Schleife anstoßen
        threading.Timer(0.8, shared.poke).start()
        return jsonify(ok=True)

    @app.get("/api/devices")
    def devices():
        try:
            return jsonify(devices=[asdict(d) for d in sp.devices()])
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status

    @app.post("/api/transfer")
    def transfer():
        body = request.get_json(silent=True) or {}
        try:
            sp.transfer(str(body["id"]), bool(body.get("play", True)))
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status
        threading.Timer(1.5, shared.poke).start()
        return jsonify(ok=True)

    @app.get("/api/settings")
    def get_settings():
        return jsonify(core.editable_settings(shared.cfg))

    @app.post("/api/settings")
    def set_settings():
        new = core.apply_settings(shared.cfg, request.get_json(silent=True) or {})
        shared.poke(redraw=True)
        return jsonify(new)

    # ------------------------------------------------ Verlauf & Statistik
    @app.get("/api/history")
    def history():
        if (r := need_history()):
            return r
        before = request.args.get("before", type=float)
        return jsonify(items=shared.stats.recent(before, request.args.get("limit", 60, type=int),
                                                  request.args.get("kind", ""), request.args.get("q", "").strip()))

    @app.get("/api/resume")
    def resume():
        if (r := need_history()):
            return r
        return jsonify(items=shared.stats.resume())

    @app.get("/api/stats")
    def stats():
        if (r := need_history()):
            return r
        data = shared.stats.overview(request.args.get("range", "month"), request.args.get("offset", 0, type=int))
        data["genres_pending"] = shared.enricher.pending() if shared.enricher else 0
        return jsonify(data)

    @app.get("/api/genre")
    def genre():
        if (r := need_history()):
            return r
        return jsonify(shared.stats.genre_detail(request.args.get("name", ""), request.args.get("range", "month"),
                                                 request.args.get("offset", 0, type=int)))

    @app.post("/api/play")
    def play_uri():
        body = request.get_json(silent=True) or {}
        uri = str(body.get("uri") or "")
        if not uri.startswith("spotify:"):
            return jsonify(error="Dieser Eintrag hat keine Spotify-Adresse."), 400
        kind = uri.split(":")[1] if uri.count(":") >= 2 else ""
        pb = shared.playback
        device = pb.device_id if pb and pb.device_id else None
        try:
            if body.get("uris"):                                # gesicherte Woche ab einem Song abspielen
                sp.start_uris([str(u) for u in body["uris"]][:100], device)
                threading.Timer(1.2, shared.poke).start()
                return jsonify(ok=True)
            if body.get("context"):                             # z. B. Discover Weekly ab diesem Song
                sp.start_context(str(body["context"]), device, offset=uri)
                threading.Timer(1.2, shared.poke).start()
                return jsonify(ok=True)
            if body.get("queue"):
                if kind not in ("track", "episode"):
                    return jsonify(error="In die Warteschlange passen nur Songs und Folgen."), 400
                sp.add_to_queue(uri)
            elif kind in ("album", "playlist", "artist", "show"):
                sp.start_context(uri, device)
            else:
                sp.start(uri, int(body.get("position_ms") or 0), device)
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status
        threading.Timer(1.2, shared.poke).start()
        return jsonify(ok=True)

    @app.post("/api/import")
    def import_export():
        if (r := need_history()):
            return r
        files = request.files.getlist("files")
        if not files:
            return jsonify(error="Keine Datei ausgewählt."), 400
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, f in enumerate(files):
                p = Path(tmp) / f"upload{i}"
                f.save(p)
                paths.append(p)
            try:
                result = shared.history.import_files(paths)
            except Exception as e:
                log.exception("Import fehlgeschlagen")
                return jsonify(error=f"Datei konnte nicht gelesen werden: {e}"), 400
        if not result["imported"] and not result["duplicates"]:
            return jsonify(error="In den Dateien war kein Streaming-Verlauf. Gesucht wird nach "
                                 "Streaming_History_Audio_*.json oder StreamingHistory*.json."), 400
        return jsonify(result)

    # ------------------------------------------------ Suche & Playlists
    @app.get("/api/search")
    def search():
        q = request.args.get("q", "").strip()
        if len(q) < 2:
            return jsonify(results={})
        t = request.args.get("type", "all")
        types = sp.SEARCH_TYPES if t == "all" else tuple(x for x in t.split(",") if x in sp.SEARCH_TYPES)
        try:
            return jsonify(results=sp.search(q, types or sp.SEARCH_TYPES))
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status

    @app.get("/api/my-playlists")
    def my_playlists():
        try:
            return jsonify(items=sp.my_playlists())
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status

    @app.get("/api/auto-playlists")
    def auto_playlists():
        if not shared.playlists:
            return jsonify(error="Braucht den Verlauf ([history] enabled = true)."), 404
        h = shared.history
        return jsonify(items=shared.playlists.status(), last_day=h.get("playlists_last_day"),
                       settings=core.editable_settings(shared.cfg)["playlists"])

    @app.post("/api/auto-playlists/sync")
    def auto_playlists_sync():
        if not shared.playlists:
            return jsonify(error="Braucht den Verlauf."), 404
        body = request.get_json(silent=True) or {}
        keys = [body["key"]] if body.get("key") else None
        return jsonify(results=shared.playlists.sync(keys))

    # ------------------------------------------------ Neuheiten
    @app.get("/api/neu")
    def news():
        if not shared.releases:
            return jsonify(error="Braucht den Verlauf ([history] enabled = true)."), 404
        days = max(1, min(365, request.args.get("days", 30, type=int)))
        data = shared.releases.overview(days, request.args.get("type", "all"), request.args.get("seen", type=float))
        data["settings"] = core.editable_settings(shared.cfg)["releases"]
        return jsonify(data)

    @app.get("/api/neu/unseen")
    def news_unseen():
        if not shared.releases or not shared.cfg["releases"]["enabled"]:
            return jsonify(releases=0, episodes=0)
        r, e = shared.releases.unseen()
        return jsonify(releases=r, episodes=e)

    @app.post("/api/neu/seen")
    def news_seen():
        if shared.releases:
            shared.releases.mark_seen()
            shared.poke(redraw=shared.mode == "sleep")   # Hinweis auf dem Display verschwindet
        return jsonify(ok=True)

    @app.post("/api/neu/refresh")
    def news_refresh():
        if not shared.releases:
            return jsonify(error="Braucht den Verlauf."), 404
        shared.releases.refresh_now()
        return jsonify(ok=True)

    @app.post("/api/library/save")
    def library_save():
        uri = str((request.get_json(silent=True) or {}).get("uri") or "")
        if not uri.startswith("spotify:"):
            return jsonify(error="Ungültige Spotify-Adresse."), 400
        try:
            sp.save_to_library([uri])
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status
        return jsonify(ok=True)

    # ------------------------------------------------ Discover Weekly & Release Radar
    @app.get("/api/mixes")
    def mixes_get():
        if not shared.mixes:
            return jsonify(error="Braucht den Verlauf."), 404
        from mixes import KINDS
        out = {}
        for kind in KINDS:
            week = request.args.get(f"{kind}_week") or None
            out[kind] = dict(shared.mixes.snapshot(kind, week), weeks=shared.mixes.weeks(kind))
        out["settings"] = core.editable_settings(shared.cfg)["mixes"]
        out["busy"] = shared.mixes.busy
        return jsonify(out)

    @app.post("/api/mixes/capture")
    def mixes_capture():
        if not shared.mixes:
            return jsonify(error="Braucht den Verlauf."), 404
        kind = (request.get_json(silent=True) or {}).get("kind")
        if kind not in ("dw", "rr"):
            return jsonify(error="Unbekannt"), 400
        res = shared.mixes.capture(kind)
        shared.history.set(f"mix_last_{kind}", dict(res, time=time.time()))
        return jsonify(res), (200 if res["ok"] else 409)

    @app.post("/api/mixes/save")
    def mixes_save():
        if not shared.mixes:
            return jsonify(error="Braucht den Verlauf."), 404
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(shared.mixes.save_playlist(body.get("kind"), body.get("week")))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status

    # ------------------------------------------------ Rückblick
    @app.get("/api/wrapped")
    def wrapped():
        if (r := need_history()):
            return r
        return jsonify(shared.stats.wrapped(request.args.get("range", "year"), request.args.get("offset", 0, type=int)))

    @app.post("/api/wrapped/playlist")
    def wrapped_playlist():
        if not shared.playlists:
            return jsonify(error="Braucht den Verlauf."), 404
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(shared.playlists.save_period(body.get("range", "year"), int(body.get("offset", 0)),
                                                        int(body.get("size", 50))))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:
            msg, status = _error_message(e)
            return jsonify(error=msg), status

    # ------------------------------------------------ System
    @app.get("/api/system")
    def system():
        import sysinfo
        h = shared.history
        db = None
        if h is not None:
            q = h.query("SELECT COUNT(*) AS n, MIN(started_at) AS first FROM plays")[0]
            db = dict(size=Path(h.path).stat().st_size if Path(h.path).exists() else 0, plays=q["n"], first=q["first"],
                      artists=h.query("SELECT COUNT(*) AS n FROM artists")[0]["n"],
                      genres_pending=shared.enricher.pending() if shared.enricher else 0)
        sch = shared.scheduler
        return jsonify(
            system=sysinfo.collect(core.APP_DIR),
            app=dict(started=shared.started, mode=shared.mode, refreshes=shared.refreshes, image_time=shared.image_time,
                     last_ok=shared.last_ok, error=shared.error, webapp_url=core.webapp_url(shared.cfg),
                     night=core.is_night(shared.cfg), weekly=core.is_weekly_time(shared.cfg)),
            db=db, temps=list(sch.temps) if sch else [],
            backup=dict(**(shared.backup.status() if shared.backup else {}), next=sch.next_backup() if sch else None),
            playlists_last_day=h.get("playlists_last_day") if h is not None else None,
        )

    @app.get("/api/logs")
    def logs():
        level = request.args.get("level", "")
        lines = [ln for lv, ln in core.RING.lines if not level or lv in ("WARNING", "ERROR", "CRITICAL")]
        return jsonify(lines=lines[-200:])

    @app.post("/api/system/action")
    def system_action():
        import os
        import subprocess
        action = (request.get_json(silent=True) or {}).get("action")
        if action == "restart":
            log.info("Neustart der App über die Webapp")
            threading.Timer(1.0, lambda: os._exit(3)).start()   # systemd startet sie neu
            return jsonify(ok=True, message="App startet neu, die Seite lädt in ein paar Sekunden wieder.")
        if action in ("reboot", "poweroff"):
            log.info("%s über die Webapp", "Neustart" if action == "reboot" else "Herunterfahren")
            try:
                r = subprocess.run(["sudo", "-n", "systemctl", action], capture_output=True, text=True, timeout=10)
            except Exception as e:
                return jsonify(error=f"Nicht möglich: {e}"), 500
            if r.returncode:
                return jsonify(error="Dafür fehlen Rechte (sudo ohne Passwort). Siehe README."), 403
            return jsonify(ok=True, message="Der Pi startet neu." if action == "reboot" else "Der Pi fährt herunter. "
                           "Nach etwa 20 Sekunden kannst du den Strom trennen.")
        return jsonify(error="Unbekannte Aktion"), 400

    @app.post("/api/backup/run")
    def backup_run():
        if not shared.backup:
            return jsonify(error="Braucht den Verlauf."), 404
        if shared.backup.running:
            return jsonify(error="Ein Backup läuft bereits."), 409
        threading.Thread(target=shared.backup.run, args=("manuell",), daemon=True).start()
        return jsonify(ok=True, started=True)

    @app.post("/api/backup/test")
    def backup_test():
        if not shared.backup:
            return jsonify(error="Braucht den Verlauf."), 404
        return jsonify(shared.backup.test())

    @app.get("/api/backup/list")
    def backup_list():
        if not shared.backup:
            return jsonify(error="Braucht den Verlauf."), 404
        try:
            return jsonify(items=shared.backup.list()[:30])
        except Exception as e:
            return jsonify(error=str(e)), 400

    @app.post("/api/refresh")
    def refresh():
        shared.poke(redraw=True)
        return jsonify(ok=True)

    return app


def start_web(shared: core.Shared, sp, host: str, port: int) -> None:
    app = create_app(shared, sp)
    t = threading.Thread(target=lambda: app.run(host=host, port=port, threaded=True, use_reloader=False),
                         name="webapp", daemon=True)
    t.start()
    log.info("Webapp läuft auf http://%s:%d", host, port)
