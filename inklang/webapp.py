"""Webapp im Heimnetz: http://<pi>.local:8080

Steuerung, Spotify-Connect-Geräte, Einstellungen und Live-Vorschau des Displays.
Läuft als Thread im selben Prozess wie die Display-Schleife.
"""
from __future__ import annotations

import logging
import re
import mimetypes
import tempfile
import threading
import time
from dataclasses import asdict
from pathlib import Path

from datetime import timedelta
from urllib.parse import urlparse

from flask import Flask, Response, g, has_request_context, jsonify, redirect, request, send_file, send_from_directory, session

from . import core
from . import picture as _pic
from .users import ROLE_LABEL, ROLES, SCHEMES, THEMES, Throttle, UserError, Users, secret_key

log = logging.getLogger(__name__)
mimetypes.add_type("application/manifest+json", ".webmanifest")
WEB_DIR = Path(__file__).resolve().parents[1] / "web"

# ---------------------------------------------------------------- Zugriffsregeln
# Alles, was hier nicht steht, braucht mindestens die Rolle "member".
PUBLIC = {"/login", "/setup", "/manifest.webmanifest", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/favicon.ico", "/healthz", "/api/busy"}
PUBLIC_PREFIX = ("/static/", "/demo-cover/")
GUEST = {"/", "/buehne", "/api/viz/stream", "/api/viz/palette", "/musik", "/konto", "/display.png", "/api/state", "/api/control", "/api/devices", "/api/transfer",
         "/api/search", "/api/play", "/api/my-playlists", "/api/refresh", "/api/auth/me", "/api/auth/ping", "/api/auth/logout",
         "/api/auth/password", "/api/auth/logout-all", "/api/auth/look"}
ADMIN = {"/system", "/layout", "/dns", "/https", "/fernzugriff", "/benutzer", "/api/system", "/api/logs", "/api/system/action", "/api/system/incidents/seen"}
ADMIN_PREFIX = ("/api/migrate", "/api/os", "/api/weather", "/api/backup/", "/api/dns", "/api/users", "/api/update", "/api/https", "/api/tailscale", "/api/eq", "/api/picture", "/api/layouts")
# Einstellungen, die auch Mitglieder ändern dürfen (Musik- und Neu-Seite)
MEMBER_SETTINGS = ("playlists", "releases", "mixes")
# Farbe der Browserleiste am Handy je Stil und Helligkeit
THEME_COLOR = {("papier", "light"): "#EDEEEA", ("papier", "dark"): "#1D1E1B",
               ("modern", "light"): "#F3F4F8", ("modern", "dark"): "#0D0D12"}
RESTART_AFTER_MS = 10_000      # „Zurück“ springt danach an den Songanfang statt zum vorherigen Titel


def required_role(path: str, method: str) -> str | None:
    if path in PUBLIC or path.startswith(PUBLIC_PREFIX):
        return None
    if path in ADMIN or path.startswith(ADMIN_PREFIX) or (path == "/api/settings" and method == "GET"):
        return "admin"
    if path in GUEST:
        return "guest"
    return "member"


def _error_message(e: Exception) -> tuple[str, int]:
    status = getattr(e, "http_status", 500) or 500
    msg = getattr(e, "msg", None) or str(e)
    # Originalmeldung immer ins Protokoll, sonst lässt sich nichts eingrenzen
    log.warning("Spotify-Fehler %s bei %s: %s", status, request.path if has_request_context() else "?", msg)
    detail = msg.split(":", 2)[-1].strip()[:160]
    if "scope" in msg.lower():
        return f"Fehlende Berechtigung – bitte auth.py einmal neu ausführen. (Spotify: {detail})", 403
    if status == 401:
        return f"Spotify-Anmeldung ungültig – bitte auth.py einmal neu ausführen. (Spotify: {detail})", 403   # nicht 401: das hieße für die Webapp "zum Login"
    if status == 403 and "Restriction violated" in msg:
        return "Geht gerade nicht – die Wiedergabe ist vermutlich schon pausiert oder das Gerät erlaubt es nicht.", 403
    if status == 403:
        return f"Spotify lehnt ab (Premium nötig, Konto nicht freigeschaltet oder Aktion nicht möglich). (Spotify: {detail})", 403
    if status == 404:
        return "Kein aktives Gerät – starte die Wiedergabe oder wähle ein Gerät.", 404
    return msg, status if 400 <= status < 600 else 500


def create_app(shared: core.Shared, sp, users: Users | None = None) -> Flask:
    app = Flask(__name__, static_folder=str(WEB_DIR), static_url_path="/static")
    app.config.update(
        MAX_CONTENT_LENGTH=300 * 1024 * 1024,           # Spotify-Datenexport kann groß sein
        SECRET_KEY=secret_key(),
        SESSION_COOKIE_NAME="eink_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    )
    users = users or Users()
    throttle = Throttle()

    # ------------------------------------------------ Anmeldung
    def current_user() -> dict | None:
        u = users.get(session.get("uid"))
        if u and session.get("ver") == u["ver"]:   # Passwort geändert / abgemeldet -> Sitzung ungültig
            return u
        return None

    # ------------------------------------------------ Seiten im gewählten Stil ausliefern
    # Der Stil (Papier/Modern, hell/dunkel) steht schon im <html>-Tag, wenn die Seite ankommt –
    # so blitzt beim Laden nie der falsche Stil auf.
    page_cache: dict[str, tuple[float, str]] = {}

    LOOK_COOKIE = "ink_look"     # merkt sich den Stil im Browser, damit auch Anmelde- und Fehlerseiten passen

    def look() -> tuple[str, str]:
        u = g.get("user") or current_user()
        if not u:      # nicht angemeldet: zuletzt in diesem Browser benutzter Stil, sonst Standard
            t, _, sc = (request.cookies.get(LOOK_COOKIE) or "").partition(".")
            if t in THEMES and sc in SCHEMES:
                return t, sc
        return _look_of(u)

    def remember_look(r: Response, theme: str, scheme: str) -> Response:
        v = f"{theme}.{scheme}"
        if request.cookies.get(LOOK_COOKIE) != v:
            # bewusst ohne „Secure“: nur eine Vorliebe, kein Geheimnis – so gilt sie über http und https
            r.set_cookie(LOOK_COOKIE, v, max_age=365 * 86400, samesite="Lax")
        return r

    def _look_of(u: dict | None) -> tuple[str, str]:
        w = shared.cfg["web"]
        theme = (u or {}).get("theme") or w.get("theme") or "papier"
        scheme = (u or {}).get("scheme") or w.get("scheme") or "auto"
        return (theme if theme in THEMES else "papier"), (scheme if scheme in SCHEMES else "auto")

    def page(name: str) -> Response:
        path = WEB_DIR / name
        mtime = path.stat().st_mtime
        hit = page_cache.get(name)
        if not hit or hit[0] != mtime:
            hit = page_cache[name] = (mtime, path.read_text(encoding="utf-8"))
        theme, scheme = look()
        html = hit[1].replace('<html lang="de"', f'<html lang="de" data-theme="{theme}" data-scheme="{scheme}"', 1)
        html = re.sub(r'<meta name="theme-color"[^>]*>\n?', "", html)
        if scheme == "auto":
            meta = (f'<meta name="theme-color" content="{THEME_COLOR[theme, "light"]}" media="(prefers-color-scheme: light)">\n'
                    f'<meta name="theme-color" content="{THEME_COLOR[theme, "dark"]}" media="(prefers-color-scheme: dark)">\n')
        else:
            meta = f'<meta name="theme-color" content="{THEME_COLOR[theme, scheme]}">\n'
        html = html.replace("<title>", meta + "<title>", 1)
        try:      # Design-Grundlage core-ui vor style.css (web/vendor/core-ui, Kopie aus Ben-Zoe/core-ui)
            v = int((WEB_DIR / "vendor/core-ui/core-ui.css").stat().st_mtime)
            html = html.replace('<link rel="stylesheet" href="/static/style.css">',
                                f'<link rel="stylesheet" href="/static/vendor/core-ui/core-ui.css?v={v}">\n'
                                '<link rel="stylesheet" href="/static/style.css">', 1)
        except OSError:
            pass
        try:      # Stil „Modern“ nach den Seiten-Styles, damit er sie überschreiben kann
            v = int((WEB_DIR / "modern.css").stat().st_mtime)
            html = html.replace("</head>", f'<link rel="stylesheet" href="/static/modern.css?v={v}">\n</head>', 1)
        except OSError:
            pass
        html = html.replace('href="/static/manifest.webmanifest"', 'href="/manifest.webmanifest"', 1)
        r = Response(html, mimetype="text/html")
        r.headers["Cache-Control"] = "no-cache"
        return remember_look(r, theme, scheme) if (g.get("user") or current_user()) else r

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith(("/api/", *PUBLIC_PREFIX)) or request.method != "GET":
            return jsonify(error="Nicht gefunden."), 404
        r = page("fehler.html")
        r.status_code = 404
        return r

    @app.get("/manifest.webmanifest")
    def manifest():
        """App-Manifest mit den Farben des Stils (Startbildschirm am Handy)."""
        import json
        theme, scheme = look()
        d = json.loads((WEB_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
        c = THEME_COLOR[theme, "light" if scheme == "light" else "dark"]
        d["background_color"] = d["theme_color"] = c
        r = Response(json.dumps(d, ensure_ascii=False), mimetype="application/manifest+json")
        r.headers["Cache-Control"] = "no-cache"
        return r

    @app.before_request
    def guard():
        path, method = request.path.rstrip("/") or "/", request.method
        # Über die HTTPS-Adresse, aber unverschlüsselt aufgerufen? -> auf https umleiten
        h = shared.cfg.get("https") or {}
        if core.HTTPS_ACTIVE.is_set() and not request.is_secure and h.get("domain") \
                and request.host.split(":")[0].lower() == h["domain"]:
            port = int(h.get("port", 443))
            return redirect(f"https://{h['domain']}{'' if port == 443 else f':{port}'}{request.full_path.rstrip('?')}", 308)
        # Formulare von fremden Seiten abweisen (Schutz vor CSRF)
        if method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            hosts = {request.host}
            if request.remote_addr in ("127.0.0.1", "::1") and request.headers.get("X-Forwarded-Host"):
                hosts.add(request.headers["X-Forwarded-Host"])     # über `tailscale serve` (HTTPS im Tailnet)
            if origin and urlparse(origin).netloc not in hosts:
                return jsonify(error="Anfrage von fremder Seite abgelehnt."), 403
        need = required_role(path, method)
        if need is None:
            return None
        if users.empty():                           # Erst-Einrichtung: Admin anlegen
            return (jsonify(error="Noch kein Benutzer angelegt.", setup=True), 401) if path.startswith("/api/") \
                else redirect("/setup")
        g.user = current_user()
        idle_out = False
        if g.user:
            # Automatisch abmelden nach X Minuten ohne Bedienung. Abfragen im Hintergrund
            # (GET /api/…, Bilder) zählen nicht, nur Seitenaufrufe, Aktionen und /api/auth/ping.
            idle = int(shared.cfg["web"].get("idle_logout_minutes") or 0) * 60
            now = time.time()
            act = session.get("act")
            if idle and act and now - act > idle:
                log.info("%s nach %d Min ohne Bedienung abgemeldet", g.user["name"], idle // 60)
                session.clear()
                g.user, idle_out = None, True
            else:
                passive = method == "GET" and (path.startswith("/api/") or path == "/display.png")
                if not act or (not passive and now - act > 20):   # Cookie nicht bei jedem Klick neu schreiben
                    session["act"] = now
        if not g.user:
            if path.startswith("/api/"):
                return jsonify(error="Bitte anmelden.", login=True, idle=idle_out), 401
            q = [f"next={request.full_path.rstrip('?')}"] if path != "/" else []
            if idle_out:
                q.append("idle=1")
            return redirect("/login" + ("?" + "&".join(q) if q else ""))
        if ROLES[g.user["role"]] < ROLES[need]:
            if path.startswith("/api/"):
                return jsonify(error="Dafür fehlen dir die Rechte."), 403
            return redirect("/" if g.user["role"] == "guest" else "/konto")
        return None

    running_version = core.version()      # Stand dieses Prozesses (git HEAD ändert sich schon während des Updates)

    # ------------------------------------------------ Layout (Baukasten fürs Display)
    from . import layouts as L
    thumbs: dict = {}

    def _store():
        if shared.layouts is None:
            shared.layouts = L.Store()
        return shared.layouts

    def _sample(key: str):
        """Daten für die Vorschau: laufender Song oder Beispiel. Liefert (NowPlaying, Zusatzwerte)."""
        import copy as _copy
        pb = shared.playback if key == "live" else None
        if pb is not None:
            pb = _copy.copy(pb)
            if pb.is_playing:
                pb.progress_ms = min(pb.duration_ms or 0, pb.progress_ms + int((time.time() - shared.playback_time) * 1000))
            pb.queue = list(shared.queue)
            return pb, L.extras(shared, pb)
        np = _copy.deepcopy(L.SAMPLES.get(key) or L.SAMPLES["song"])
        ex = L.extras(shared, None)
        ex.update(plays=68, today_ms=ex.get("today_ms") or 8_040_000)
        if key != "ohne_cover" and np.kind == "track":
            ex["demo_cover"] = _demo_cover()
        return np, ex

    _demo = {}

    def _demo_cover():
        if "img" not in _demo:
            _demo["img"] = L.demo_cover()
        return _demo["img"]

    def _png(img) -> Response:
        import io
        buf = io.BytesIO()
        img.convert("L").save(buf, "PNG")
        return Response(buf.getvalue(), mimetype="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/layout")
    def page_layout():
        return page("layout.html")

    @app.get("/api/layouts")
    def layouts_list():
        return jsonify(layouts=_store().all(), active=shared.cfg["display"].get("layout", L.CLASSIC),
                       widgets=L.widget_schema(), order=list(L.WIDGETS), choices=L.CHOICES, ranges=L.RANGES, samples=L.SAMPLE_NAMES,
                       playing=shared.playback is not None)

    @app.post("/api/layouts/save")
    def layouts_save():
        b = request.get_json(silent=True) or {}
        lid = _store().save(b.get("id"), b.get("name", ""), b.get("blocks"))
        if shared.cfg["display"].get("layout") == lid:
            shared.poke(redraw=True)
        return jsonify(ok=True, layout=_store().get(lid))

    @app.post("/api/layouts/delete")
    def layouts_delete():
        lid = str((request.get_json(silent=True) or {}).get("id") or "")
        if not _store().delete(lid):
            return jsonify(error="Dieses Layout gibt es nicht (Vorlagen lassen sich nicht löschen)."), 404
        if shared.cfg["display"].get("layout") == lid:
            core.apply_settings(shared.cfg, {"display": {"layout": L.CLASSIC}})
            shared.poke(redraw=True)
        return jsonify(ok=True)

    @app.post("/api/layouts/activate")
    def layouts_activate():
        lid = str((request.get_json(silent=True) or {}).get("id") or "")
        if not _store().get(lid):
            return jsonify(error="Dieses Layout gibt es nicht."), 404
        core.apply_settings(shared.cfg, {"display": {"layout": lid}})
        shared.poke(redraw=True)
        log.info("Display-Layout: %s (von %s)", _store().get(lid)["name"], g.user["name"])
        return jsonify(ok=True, active=lid)

    @app.post("/api/layouts/preview")
    def layouts_preview():
        b = request.get_json(silent=True) or {}
        np, ex = _sample(str(b.get("sample") or "live"))
        lid = b.get("id")
        if lid == L.CLASSIC and b.get("blocks") is None:
            return _png(L.render(L.CLASSIC, _store(), np, ex, shared.cfg["behaviour"]["show_cover"])
                        if not ex.get("demo_cover") else L.draw_layout(L.PRESETS[L.CLASSIC][1], np, ex))
        blocks = L.clean_blocks(b["blocks"]) if b.get("blocks") is not None else ((_store().get(lid) or {}).get("blocks") or [])
        return _png(L.draw_layout(blocks, np, ex))

    @app.get("/api/layouts/thumb/<lid>.png")
    def layouts_thumb(lid):
        lay = _store().get(lid)
        if not lay:
            return jsonify(error="Unbekannt"), 404
        key = (lid, lay.get("updated", 0), shared.playback.item_id if shared.playback else "", int(time.time() // 120))
        if key not in thumbs:
            np, ex = _sample("live" if shared.playback else "song")
            img = (L.render(L.CLASSIC, _store(), np, ex, shared.cfg["behaviour"]["show_cover"])
                   if lid == L.CLASSIC and not ex.get("demo_cover") else L.draw_layout(lay["blocks"], np, ex))
            if len(thumbs) > 40:
                thumbs.clear()
            thumbs[key] = img
        return _png(thumbs[key])

    # ------------------------------------------------ Bühne (Visualisierung)
    @app.get("/buehne")
    def page_buehne():
        return page("buehne.html")

    @app.get("/api/viz/stream")
    def viz_stream():
        if not shared.viz:
            return jsonify(error="Nicht verfügbar."), 404
        resp = Response(shared.viz.stream(), mimetype="text/event-stream")
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    @app.get("/api/viz/palette")
    def viz_palette():
        """Drei kräftige Farben aus dem aktuellen Cover (für „Farbe: Cover“)."""
        pb = shared.playback
        url = pb.cover_url if pb else None
        if not url:
            return jsonify(colors=[])
        try:
            import io
            from PIL import Image
            if not url.startswith("http"):                       # Demo-Modus: lokale Datei
                from .fake_spotify import DEMO_COVER_DIR
                data = (DEMO_COVER_DIR / Path(url).name).read_bytes()
            else:
                from . import render
                data = render._download(url)
            img = Image.open(io.BytesIO(data)).convert("RGB").resize((48, 48))
            pal = img.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
            counts = sorted(pal.getcolors() or [], reverse=True)
            p = pal.getpalette()
            cols = []
            import colorsys
            for n, i in counts:
                r, gg, b = p[i * 3:i * 3 + 3]
                h, s, v = colorsys.rgb_to_hsv(r / 255, gg / 255, b / 255)
                cols.append((s * min(v, 0.9) * (n ** 0.3), (h, s, v)))
            cols.sort(reverse=True)
            out = []
            for _, (h, s, v) in cols[:3]:
                r, gg, b = colorsys.hsv_to_rgb(h, max(s, 0.55), max(v, 0.85))     # für dunklen Hintergrund aufhellen
                out.append("#%02x%02x%02x" % (int(r * 255), int(gg * 255), int(b * 255)))
            return jsonify(colors=out, url=url)
        except Exception as e:
            log.debug("Cover-Farben: %s", e)
            return jsonify(colors=[])

    @app.get("/api/track-facts")
    def track_facts():
        if not shared.stats:
            return jsonify(plays=0)
        item = request.args.get("id", "")
        return jsonify(shared.stats.track_facts(item) if item else dict(plays=0))

    @app.get("/api/busy")
    def busy():
        """Sperrbildschirm: alle Seiten fragen hier nach, ob gerade ein Update oder Neustart läuft."""
        from . import osupdate
        u = shared.updater
        b = (u.busy() if u else None) or osupdate.busy() or shared.busy
        err = ((u.state.get("error") or "") if u else "") or osupdate.error()
        return jsonify(busy=b, version=running_version, error=err)

    @app.get("/healthz")
    def healthz():      # für den eigenen Wachhund (health.py): antwortet die Webapp?
        return Response("ok", mimetype="text/plain")

    @app.get("/favicon.ico")
    def favicon():      # Browser fragen das oft direkt an, auch ohne <link rel="icon">
        return send_from_directory(WEB_DIR / "icons", "favicon.ico", max_age=7 * 86400)

    @app.get("/login")
    def page_login():
        return redirect("/setup") if users.empty() else page("login.html")

    @app.get("/setup")
    def page_setup():
        return page("login.html") if users.empty() else redirect("/login")

    @app.get("/api/auth/status")
    def auth_status():
        u = current_user()
        return jsonify(setup=users.empty(), user=Users.public(u) if u else None)

    def _login(u: dict, remember: bool) -> None:
        session.clear()
        session.permanent = bool(remember)
        session["uid"], session["ver"] = u["id"], u["ver"]
        session["act"] = time.time()

    @app.post("/api/auth/setup")
    def auth_setup():
        if not users.empty():
            return jsonify(error="Es gibt schon einen Admin. Bitte anmelden."), 409
        b = request.get_json(silent=True) or {}
        try:
            u = users.add(b.get("name", ""), b.get("password", ""), "admin")
        except UserError as e:
            return jsonify(error=str(e)), 400
        _login(users.get(u["id"]), True)
        log.info("Erster Admin angelegt: %s", u["name"])
        return jsonify(ok=True, user=u)

    @app.post("/api/auth/login")
    def auth_login():
        ip = request.remote_addr or "?"
        wait = throttle.wait(ip)
        if wait:
            return jsonify(error=f"Zu viele Fehlversuche. Bitte in {wait // 60 + 1} Minuten erneut versuchen."), 429
        b = request.get_json(silent=True) or {}
        u = users.verify(b.get("name", ""), b.get("password", ""))
        if not u:
            throttle.fail(ip)
            time.sleep(0.5)
            log.warning("Fehlgeschlagene Anmeldung für „%s“ von %s", str(b.get("name", ""))[:32], ip)
            return jsonify(error="Name oder Passwort stimmt nicht."), 401
        throttle.ok(ip)
        _login(u, b.get("remember", True))
        return jsonify(ok=True, user=Users.public(u))

    @app.post("/api/auth/logout")
    def auth_logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/auth/me")
    def auth_me():
        me = Users.public(g.user)
        me["idle_logout_minutes"] = int(shared.cfg["web"].get("idle_logout_minutes") or 0)
        me["look_default"] = {"theme": shared.cfg["web"].get("theme", "papier"), "scheme": shared.cfg["web"].get("scheme", "auto")}
        if g.user["role"] == "admin" and shared.updater:
            me["update_available"] = shared.updater.state["behind"] > 0
        return jsonify(me)

    @app.post("/api/auth/look")
    def auth_look():
        """Eigener Stil: theme papier|modern, scheme auto|light|dark; null = Standard aus System."""
        b = request.get_json(silent=True) or {}
        try:
            users.set_look(g.user["id"], b.get("theme") or None, b.get("scheme") or None)
        except UserError as e:
            return jsonify(error=str(e)), 400
        u = users.get(g.user["id"])
        eff = _look_of(u)
        return remember_look(jsonify(ok=True, theme=u.get("theme"), scheme=u.get("scheme"), effective=dict(zip(("theme", "scheme"), eff))), *eff)

    @app.post("/api/auth/ping")
    def auth_ping():
        """Die Seite meldet: jemand bedient gerade (Tippen, Scrollen) – zählt gegen das Abmelden."""
        return jsonify(ok=True)

    # ------------------------------------------------ HTTPS
    def _https_changed() -> None:
        if shared.servers:
            shared.servers.sync_https()
        if shared.dns and shared.cfg["dns"].get("enabled"):
            try:
                shared.dns.apply()            # Adresse im Heimnetz auf den Pi zeigen lassen
            except Exception as e:
                log.warning("DNS nach HTTPS-Änderung: %s", e)

    if shared.tls:
        shared.tls.on_change = _https_changed

    @app.get("/https")
    def page_https():
        return page("https.html")

    @app.get("/api/https")
    def https_status():
        if not shared.tls:
            return jsonify(available=False)
        st = core.editable_settings(shared.cfg)["https"]
        return jsonify(available=True, settings=st, **shared.tls.status(),
                       server=shared.servers.status() if shared.servers else {},
                       lan_ip=core.lan_ip(), dns_enabled=bool(shared.cfg["dns"].get("enabled")),
                       active=core.HTTPS_ACTIVE.is_set())

    @app.post("/api/https/settings")
    def https_settings():
        if not shared.tls:
            return jsonify(error="Nicht verfügbar."), 404
        b = (request.get_json(silent=True) or {}).get("https") or {}
        if "domain" in b:
            b["domain"] = str(b["domain"]).strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
            if b["domain"] and not __import__("inklang.tls", fromlist=["tls"]).valid_domain(b["domain"]):
                return jsonify(error="Das sieht nicht nach einer Adresse aus, z. B. ben-eink.dedyn.io"), 400
        if "token" in b:
            b["token"] = str(b["token"]).strip()
        old_domain = shared.cfg["https"].get("domain")
        res = core.apply_settings(shared.cfg, {"https": b})
        if res.get("errors"):
            return jsonify(error=", ".join(res["errors"])), 400
        if shared.cfg["https"].get("enabled") and not shared.tls.ready():
            msg = "Gespeichert. HTTPS startet, sobald ein Zertifikat da ist."
        else:
            msg = "Gespeichert."
        if old_domain != shared.cfg["https"].get("domain"):
            msg += " Neue Adresse: bitte das Zertifikat neu holen."
        _https_changed()
        return jsonify(ok=True, message=msg)

    @app.post("/api/https/issue")
    def https_issue():
        if not shared.tls:
            return jsonify(error="Nicht verfügbar."), 404
        if not shared.tls.start_issue():
            return jsonify(error="Läuft bereits."), 409
        log.info("HTTPS: Zertifikat angefordert von %s", g.user["name"])
        return jsonify(ok=True)

    @app.post("/api/https/point")
    def https_point():
        if not shared.tls:
            return jsonify(error="Nicht verfügbar."), 404
        try:
            return jsonify(ok=True, message=shared.tls.point_dns())
        except Exception as e:
            return jsonify(error=str(e)), 400

    # ------------------------------------------------ Updates
    @app.get("/api/update")
    def update_status():
        if not shared.updater:
            return jsonify(available=False)
        return jsonify(available=True, **shared.updater.status())

    @app.post("/api/update/check")
    def update_check():
        if not shared.updater:
            return jsonify(error="Updates per Knopf sind hier nicht verfügbar."), 404
        return jsonify(available=True, **shared.updater.check())

    @app.post("/api/update/install")
    def update_install():
        if not shared.updater:
            return jsonify(error="Updates per Knopf sind hier nicht verfügbar."), 404
        if not shared.updater.start_install():
            return jsonify(error="Ein Update läuft bereits."), 409
        log.info("Update gestartet von %s", g.user["name"])
        return jsonify(ok=True)

    @app.post("/api/update/rollback")
    def update_rollback():
        if not shared.updater or not shared.updater.start_rollback():
            return jsonify(error="Keine vorherige Version gespeichert oder ein Update läuft."), 409
        log.info("Zurück zur vorherigen Version, gestartet von %s", g.user["name"])
        return jsonify(ok=True)

    @app.post("/api/auth/password")
    def auth_password():
        b = request.get_json(silent=True) or {}
        if not users.verify(g.user["name"], b.get("old", "")):
            return jsonify(error="Das bisherige Passwort stimmt nicht."), 400
        try:
            users.set_password(g.user["id"], b.get("new", ""))
        except UserError as e:
            return jsonify(error=str(e)), 400
        _login(users.get(g.user["id"]), session.permanent)   # dieses Gerät bleibt angemeldet
        return jsonify(ok=True)

    @app.post("/api/auth/logout-all")
    def auth_logout_all():
        users.logout_everywhere(g.user["id"])
        _login(users.get(g.user["id"]), session.permanent)
        return jsonify(ok=True)

    # ------------------------------------------------ Benutzerverwaltung (Admin)
    @app.get("/api/users")
    def users_list():
        return jsonify(items=users.all(), me=g.user["id"], roles=ROLE_LABEL)

    @app.post("/api/users")
    def users_add():
        b = request.get_json(silent=True) or {}
        try:
            u = users.add(b.get("name", ""), b.get("password", ""), b.get("role", "member"))
        except UserError as e:
            return jsonify(error=str(e)), 400
        log.info("%s hat Benutzer %s angelegt (%s)", g.user["name"], u["name"], u["role"])
        return jsonify(u)

    @app.post("/api/users/<uid>")
    def users_change(uid):
        b = request.get_json(silent=True) or {}
        try:
            if "role" in b:
                users.set_role(uid, b["role"])
            if b.get("password"):
                users.set_password(uid, b["password"])
            if b.get("delete"):
                users.delete(uid)
        except UserError as e:
            return jsonify(error=str(e)), 400
        return jsonify(ok=True)

    # ------------------------------------------------ DNS (Admin)
    @app.get("/dns")
    def page_dns():
        return page("dns.html")

    def need_dns():
        if not shared.dns:
            return jsonify(error="DNS braucht den Verlauf ([history] enabled = true)."), 404
        return None

    @app.get("/api/dns")
    def dns_get():
        if (r := need_dns()):
            return r
        from . import dns as dnsmod
        return jsonify(settings=core.editable_settings(shared.cfg)["dns"], status=shared.dns.status(),
                       stats=shared.dns.stats(),
                       upstreams=[{"key": k, "name": v[0], "hint": v[1], "ips": v[2]} for k, v in dnsmod.UPSTREAMS.items()],
                       blocklists=[{"key": k, "name": v[0], "hint": v[1]} for k, v in dnsmod.BLOCKLISTS.items()])

    @app.post("/api/dns/settings")
    def dns_settings():
        if (r := need_dns()):
            return r
        from . import dns as dnsmod
        b = request.get_json(silent=True) or {}
        if "hosts" in b:
            hosts = []
            for hst in b["hosts"][:100]:
                n, ip = str(hst.get("name", "")).strip().lower(), str(hst.get("ip", "")).strip()
                if not dnsmod.LABEL_RE.match(n):
                    return jsonify(error=f"„{n}“ ist kein gültiger Name (z. B. nas.home)."), 400
                try:
                    import ipaddress
                    ipaddress.ip_address(ip)
                except ValueError:
                    return jsonify(error=f"„{ip}“ ist keine gültige IP-Adresse."), 400
                hosts.append({"name": n, "ip": ip})
            b["hosts"] = hosts
        if "pi_name" in b and b["pi_name"] and not dnsmod.LABEL_RE.match(b["pi_name"].strip().lower()):
            return jsonify(error="Der Name für den Pi braucht einen Punkt, z. B. inklang.home."), 400
        for key in ("allow",):
            if key in b:
                bad = [d for d in b[key] if d.strip() and not dnsmod.DOMAIN_RE.match(d.strip().lower())]
                if bad:
                    return jsonify(error=f"Keine gültige Domain: {bad[0]}"), 400
        if "custom_lists" in b:
            bad = [u for u in b["custom_lists"] if u.strip() and not u.strip().startswith("https://")]
            if bad:
                return jsonify(error="Eigene Listen müssen mit https:// beginnen."), 400
        lists_before = (list(shared.cfg["dns"]["lists"]), list(shared.cfg["dns"]["custom_lists"]))
        new = core.apply_settings(shared.cfg, {"dns": b})
        if new.get("errors"):
            return jsonify(error=", ".join(new["errors"])), 400
        lists_changed = lists_before != (shared.cfg["dns"]["lists"], shared.cfg["dns"]["custom_lists"])
        need_lists = shared.cfg["dns"]["blocking"] and (lists_changed or not (shared.history.get("dns_lists") or {}).get("_total"))
        if need_lists:                       # Listen laden dauert – im Hintergrund
            def job():
                shared.dns.update_lists()
                shared.dns.apply()
            threading.Thread(target=job, daemon=True).start()
            return jsonify(ok=True, background=True)
        res = shared.dns.apply()
        if not res.get("ok"):
            return jsonify(error=res.get("error") or "Übernehmen fehlgeschlagen"), 500
        return jsonify(ok=True)

    @app.post("/api/dns/lists")
    def dns_lists():
        if (r := need_dns()):
            return r
        def job():
            shared.dns.update_lists()
            shared.dns.apply()
        threading.Thread(target=job, daemon=True).start()
        return jsonify(ok=True)

    @app.post("/api/dns/pause")
    def dns_pause():
        if (r := need_dns()):
            return r
        minutes = max(0, min(240, int((request.get_json(silent=True) or {}).get("minutes", 10))))
        res = shared.dns.pause(minutes)
        return jsonify(res), (200 if res.get("ok") else 500)

    @app.post("/api/dns/check")
    def dns_check():
        if (r := need_dns()):
            return r
        return jsonify(shared.dns.check())

    @app.post("/api/dns/allow")
    def dns_allow():
        if (r := need_dns()):
            return r
        from . import dns as dnsmod
        d = str((request.get_json(silent=True) or {}).get("domain", "")).strip().lower()
        if not dnsmod.DOMAIN_RE.match(d):
            return jsonify(error="Keine gültige Domain."), 400
        allow = list(shared.cfg["dns"]["allow"])
        if d not in allow:
            allow.append(d)
        core.apply_settings(shared.cfg, {"dns": {"allow": allow}})
        res = shared.dns.apply()
        return jsonify(res), (200 if res.get("ok") else 500)

    # ------------------------------------------------ Fernzugriff (Tailscale)
    @app.get("/fernzugriff")
    def page_remote():
        return page("fernzugriff.html")

    @app.get("/api/tailscale")
    def ts_status():
        return jsonify(shared.tailscale.status()) if shared.tailscale else (jsonify(error="Nicht verfügbar."), 404)

    @app.post("/api/tailscale/<action>")
    def ts_action(action):
        t = shared.tailscale
        if not t:
            return jsonify(error="Nicht verfügbar."), 404
        b = request.get_json(silent=True) or {}
        fn = {"install": t.install, "connect": t.connect, "disconnect": t.disconnect, "logout": t.logout,
              "https": lambda: t.https(bool(b.get("on")))}.get(action)
        if not fn:
            return jsonify(error="Unbekannte Aktion."), 404
        log.info("Tailscale: %s%s (von %s)", action, f" {'an' if b.get('on') else 'aus'}" if action == "https" else "", g.user["name"])
        res = fn()
        return jsonify({**res, "status": t.status()}), (200 if res.get("ok") or res.get("enable_url") else 400)

    @app.get("/konto")
    def page_account():
        return page("konto.html")

    @app.get("/benutzer")
    def page_users():
        return page("benutzer.html")

    @app.get("/")
    def index():
        return page("index.html")

    @app.get("/verlauf")
    def page_history():
        return page("verlauf.html")

    @app.get("/statistik")
    def page_stats():
        return page("statistik.html")

    @app.get("/musik")
    def page_music():
        return page("musik.html")

    @app.get("/rueckblick")
    def page_wrapped():
        return page("rueckblick.html")

    @app.get("/system")
    def page_system():
        return page("system.html")

    @app.get("/neu")
    def page_new():
        return page("neu.html")

    @app.get("/demo-cover/<name>")
    def demo_cover(name):
        from .fake_spotify import DEMO_COVER_DIR      # nur im Demo-Modus vorhanden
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
        shared.web_seen = time.time()       # Display-Schleife fragt Spotify dann öfter ab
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
                       display_on=bool(shared.cfg["display"].get("enabled", True)),
                       picture=dict(on=bool(shared.cfg["display"].get("picture")), saved=_pic.exists(),
                                    fit=shared.cfg["display"].get("picture_fit", "fill"), stamp=_pic.stamp()),
                       display_error=getattr(shared.display, "error", ""),
                       limited_until=shared.limited_until,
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
                # Wie in der Spotify-App: nach den ersten 10 Sekunden erst an den Songanfang
                pb = shared.playback
                pos = 0
                if pb and pb.duration_ms:
                    pos = pb.progress_ms + (int((time.time() - shared.playback_time) * 1000) if pb.is_playing else 0)
                if pos > RESTART_AFTER_MS:
                    sp.seek(0)
                    pb.progress_ms, shared.playback_time = 0, time.time()
                    threading.Timer(0.8, shared.poke).start()
                    return jsonify(ok=True, restarted=True)
                sp.previous()
            elif action == "volume":
                sp.volume(int(body.get("value", 50)))
            elif action == "shuffle":
                sp.shuffle(bool(body.get("value")))
            elif action == "repeat":
                v = str(body.get("value") or "off")
                if v not in ("off", "context", "track"):
                    return jsonify(error="Unbekannter Wiederhol-Modus"), 400
                sp.repeat(v)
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
        body = request.get_json(silent=True) or {}
        if g.user["role"] != "admin":           # Mitglieder: nur Musik- und Neu-Einstellungen
            if set(body) - set(MEMBER_SETTINGS):
                return jsonify(error="Diese Einstellungen darf nur ein Admin ändern."), 403
        new = core.apply_settings(shared.cfg, body)
        shared.poke(redraw=True)
        if g.user["role"] != "admin":
            new = {k: v for k, v in new.items() if k in MEMBER_SETTINGS or k == "errors"}
        return jsonify(new)

    # ------------------------------------------------ Umzug von einem anderen Inklang
    from . import migrate as _mig

    def _restart_for_import():
        shared.busy = dict(kind="restart", since=time.time())
        if shared.health:
            shared.health.stop_clean()
        threading.Timer(1.5, lambda: __import__("os")._exit(3)).start()   # systemd startet neu

    migrator = _mig.Migrator(shared, core.APP_DIR, restart=_restart_for_import)

    @app.get("/api/migrate/export")
    def migrate_export():
        """Kompletter Stand dieses Geräts als ZIP – holt sich das neue Gerät beim Umzug."""
        import shutil
        from .backup import Backup
        bk = shared.backup or Backup(shared.cfg, shared.history, core.APP_DIR)
        try:
            path = _mig.export(bk, core.APP_DIR, running_version)
        except Exception as e:
            log.exception("Export für den Umzug fehlgeschlagen")
            return jsonify(error=f"Export fehlgeschlagen: {e}"), 500
        log.info("Export für den Umzug an %s (%s)", request.remote_addr, g.user["name"])
        resp = send_file(path, mimetype="application/zip", as_attachment=True, download_name=path.name)
        resp.call_on_close(lambda: shutil.rmtree(path.parent, ignore_errors=True))
        return resp

    @app.get("/api/migrate")
    def migrate_status():
        return jsonify(migrator.status())

    @app.post("/api/migrate/import")
    def migrate_import():
        b = request.get_json(silent=True) or {}
        try:
            migrator.start(b.get("url", ""), b.get("name", ""), b.get("password", ""), bool(b.get("poweroff")))
        except _mig.MigrateError as e:
            return jsonify(error=str(e)), 400
        log.info("Umzug gestartet von %s: Quelle %s", g.user["name"], b.get("url"))
        return jsonify(migrator.status())

    # ------------------------------------------------ System-Updates (apt)
    @app.get("/api/os")
    def os_status():
        from . import osupdate
        return jsonify(osupdate.status())

    @app.post("/api/os/check")
    def os_check():
        from . import osupdate
        try:
            data = osupdate.call("check", timeout=600)
        except RuntimeError as e:
            return jsonify(error=str(e)), 502
        log.info("System-Pakete geprüft: %s ausstehend", data.get("count"))
        return jsonify(osupdate.status())

    @app.post("/api/os/upgrade")
    def os_upgrade():
        from . import osupdate
        try:
            osupdate.call("upgrade", timeout=30)
        except RuntimeError as e:
            return jsonify(error=str(e)), 502
        log.info("System-Update gestartet von %s, danach Neustart", g.user["name"])
        return jsonify(ok=True)

    # ------------------------------------------------ Wetter (großes Display)
    @app.get("/api/weather")
    def weather_now():
        w = getattr(shared, "weather", None)
        data = w.get(wait=True) if w is not None else None
        return jsonify(data=data, error=getattr(w, "error", "") if w is not None else "")

    @app.get("/api/weather/geocode")
    def weather_geocode():
        from . import weather as _w
        try:
            return jsonify(results=_w.geocode(request.args.get("q", "")))
        except Exception as e:
            log.warning("Ortssuche fehlgeschlagen: %s", e)
            return jsonify(error="Ortssuche gerade nicht möglich – keine Verbindung zu Open-Meteo?"), 502

    # ------------------------------------------------ Verlauf & Statistik
    @app.get("/api/history")
    def history():
        if (r := need_history()):
            return r
        before = request.args.get("before", type=float)
        return jsonify(items=shared.stats.recent(before, request.args.get("limit", 60, type=int),
                                                  request.args.get("kind", ""), request.args.get("q", "").strip()))

    @app.post("/api/devices/alias")
    def device_alias():
        if (r := need_history()):
            return r
        b = request.get_json(silent=True) or {}
        raws = b.get("raw") if isinstance(b.get("raw"), list) else [b.get("raw")]
        raws = [str(x) for x in raws if x]
        if not raws:
            return jsonify(error="Welches Gerät?"), 400
        for raw in raws:                    # zusammengefasste Geräte bekommen alle den neuen Namen
            shared.stats.set_device_alias(raw, str(b.get("name") or ""))
        return jsonify(ok=True, aliases=shared.stats.device_aliases())

    @app.get("/api/resume")
    def resume():
        if (r := need_history()):
            return r
        items = shared.stats.resume()
        # Bei Spotify nachfragen, wie weit die Folge wirklich ist (woanders zu Ende gehört?).
        # Höchstens 3 Anfragen je Aufruf, jede Folge höchstens alle 6 Stunden – schont das Kontingent.
        if hasattr(sp, "episode_resume") and not (hasattr(sp, "limited_until") and sp.limited_until("episode")):
            states, asked = shared.stats.episode_states(), 0
            for it in items:
                eid = it["uri"].rsplit(":", 1)[-1]
                st = states.get(eid)
                if st and st["at"] >= it["ended_at"] and time.time() - st["at"] < 6 * 3600:
                    continue
                if asked >= 3:
                    break
                asked += 1
                try:
                    res = sp.episode_resume(eid)
                except Exception as e:
                    log.debug("Stand der Folge %s: %s", eid, e)
                    break
                if res is not None:
                    shared.stats.set_episode_state(eid, *res)
            if asked:
                items = shared.stats.resume()
        return jsonify(items=items)

    @app.post("/api/resume/hide")
    def resume_hide():
        if (r := need_history()):
            return r
        key = str((request.get_json(silent=True) or {}).get("key") or "")
        if not key:
            return jsonify(error="Welche Folge?"), 400
        shared.stats.hide_resume(key)
        return jsonify(ok=True)

    @app.get("/api/stats")
    def stats():
        if (r := need_history()):
            return r
        data = shared.stats.overview(request.args.get("range", "month"), request.args.get("offset", 0, type=int))
        data["genres_pending"] = shared.enricher.pending() if shared.enricher else 0
        return jsonify(data)

    @app.get("/api/stats/today")
    def stats_today():
        if (r := need_history()):
            return r
        return jsonify(shared.stats.day_forecast())

    @app.get("/api/stats/profile")
    def stats_profile():
        if (r := need_history()):
            return r
        return jsonify(shared.stats.day_profile(request.args.get("range", "month"), request.args.get("offset", 0, type=int)))

    @app.get("/api/genre")
    def genre():
        if (r := need_history()):
            return r
        return jsonify(shared.stats.genre_detail(request.args.get("name", ""), request.args.get("range", "month"),
                                                 request.args.get("offset", 0, type=int)))

    def _start_device() -> str | None:
        """Wohin abspielen: laufendes Gerät; läuft nichts, das aktive – sonst der Pi-Lautsprecher."""
        pb = shared.playback
        if pb and pb.device_id:
            return pb.device_id
        try:
            devices = sp.devices()
        except Exception:
            return None
        active = next((d for d in devices if d.is_active), None)
        if active:
            return active.id
        names = {(shared.cfg["mixes"].get("device_name") or "").strip().lower(), "inklang", "spotify display"}
        pi = next((d for d in devices if d.name.strip().lower() in names), None)
        return pi.id if pi else None

    @app.post("/api/play")
    def play_uri():
        body = request.get_json(silent=True) or {}
        uri = str(body.get("uri") or "")
        if body.get("liked"):
            uri = "spotify:collection:tracks"
        if not uri.startswith("spotify:"):
            return jsonify(error="Dieser Eintrag hat keine Spotify-Adresse."), 400
        kind = uri.split(":")[1] if uri.count(":") >= 2 else ""
        device = _start_device()
        try:
            if body.get("liked"):                               # Lieblingssongs
                sp.play_liked(device)
                threading.Timer(1.2, shared.poke).start()
                return jsonify(ok=True)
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
        from .mixes import KINDS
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
        if res["ok"]:
            return jsonify(res)
        return jsonify(error=res.get("message") or "Abruf nicht möglich.", **res), 409   # Grund sichtbar machen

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
    def _health() -> dict:
        from . import health
        hl = shared.health
        return dict(incidents=hl.incidents() if hl else [], outages=health.outages(), protection=health.protection())

    @app.post("/api/system/incidents/seen")
    def incidents_seen():
        if shared.health:
            shared.health.dismiss()
        return jsonify(ok=True)

    @app.get("/api/system")
    def system():
        from . import sysinfo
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
            app=dict(version=core.version(), started=shared.started, mode=shared.mode, refreshes=shared.refreshes, image_time=shared.image_time,
                     last_ok=shared.last_ok, error=shared.error, webapp_url=core.webapp_url(shared.cfg),
                     night=core.is_night(shared.cfg), weekly=core.is_weekly_time(shared.cfg)),
            db=db, temps=list(sch.temps) if sch else [],
            backup=dict(**(shared.backup.status() if shared.backup else {}), next=sch.next_backup() if sch else None),
            playlists_last_day=h.get("playlists_last_day") if h is not None else None,
            soloist=shared.soloist.status() if shared.soloist else None,
            health=(hh := _health()),
            wlan=shared.wlan.summary(hh["outages"]) if shared.wlan else None,
            spotify=dict(**(sp.usage.snapshot() if hasattr(sp, "usage") else {}),
                         limited_until=shared.limited_until,
                         blocked=sp.blocked() if hasattr(sp, "blocked") else {},
                         background_per_hour=shared.cfg["spotify"].get("background_per_hour")),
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
            shared.busy = dict(kind="restart", since=time.time())
            if shared.health:
                shared.health.stop_clean()        # gewollter Neustart, kein Vorfall
            threading.Timer(1.0, lambda: os._exit(3)).start()   # systemd startet sie neu
            return jsonify(ok=True, message="App startet neu, die Seite lädt in ein paar Sekunden wieder.")
        if action in ("reboot", "poweroff"):
            log.info("%s über die Webapp", "Neustart" if action == "reboot" else "Herunterfahren")
            try:
                r = subprocess.run(["sudo", "-n", "systemctl", action], capture_output=True, text=True, timeout=10)
            except Exception as e:
                return jsonify(error=f"Nicht möglich: {e}"), 500
            if r.returncode:
                return jsonify(error="Dafür fehlen Rechte (sudo ohne Passwort). Einmal ./update.sh ausführen."), 403
            shared.busy = dict(kind=action, since=time.time())
            return jsonify(ok=True, message="Der Pi startet neu." if action == "reboot" else "Der Pi fährt herunter. "
                           "Nach etwa 20 Sekunden kannst du den Strom trennen.")
        return jsonify(error="Unbekannte Aktion"), 400

    # ------------------------------------------------ Eigenes Bild aufs Display
    def _pic_style() -> str:
        return shared.cfg["behaviour"].get("cover_style", "atkinson")

    @app.post("/api/picture")
    def picture_upload():
        f = request.files.get("file")
        if not f:
            return jsonify(error="Keine Datei ausgewählt."), 400
        try:
            _pic.save_upload(f.read(_pic.MAX_BYTES + 1), shared.cfg["display"].get("picture_fit", "fill"), _pic_style())
        except _pic.PictureError as e:
            return jsonify(error=str(e)), 400
        core.apply_settings(shared.cfg, {"display": {"picture": True}})
        shared.poke(redraw=True)
        log.info("Eigenes Bild hochgeladen von %s", g.user["name"])
        return jsonify(ok=True, stamp=_pic.stamp())

    @app.post("/api/picture/fit")
    def picture_fit():
        fit = (request.get_json(silent=True) or {}).get("fit")
        if fit not in ("fill", "fit"):
            return jsonify(error="Ungültig."), 400
        core.apply_settings(shared.cfg, {"display": {"picture_fit": fit}})
        if _pic.ORIGINAL.exists():
            _pic.rerender(fit, _pic_style())
            shared.poke(redraw=True)
        return jsonify(ok=True, stamp=_pic.stamp())

    @app.get("/api/picture.png")
    def picture_png():
        if not _pic.exists():
            return jsonify(error="Noch kein Bild gespeichert."), 404
        return send_file(_pic.SHOWN, mimetype="image/png", max_age=0)

    # ------------------------------------------------ Equalizer (Pi-Lautsprecher)
    @app.get("/api/eq")
    def eq_get():
        if not shared.eq:
            return jsonify(error="Equalizer nicht verfügbar."), 404
        return jsonify(shared.eq.status())

    @app.post("/api/eq")
    def eq_set():
        if not shared.eq:
            return jsonify(error="Equalizer nicht verfügbar."), 404
        from .eq import PRESETS, clean_gains
        body = request.get_json(silent=True) or {}
        new = {}
        if "enabled" in body:
            new["enabled"] = bool(body["enabled"])
        if body.get("preset") in PRESETS:
            new["gains"] = [float(x) for x in PRESETS[body["preset"]][1]]
        elif "gains" in body:
            new["gains"] = clean_gains(body["gains"])
        if new:
            core.apply_settings(shared.cfg, {"eq": new})
        res = shared.eq.apply()
        return jsonify(**shared.eq.status(running=res["live"]), live=res["live"])

    @app.post("/api/eq/install")
    def eq_install():
        if not shared.eq:
            return jsonify(error="Equalizer nicht verfügbar."), 404
        res = shared.eq.install()
        return jsonify(**shared.eq.status(), ok=res["ok"], message=res["message"])

    @app.post("/api/backup/run")
    def backup_run():
        if not shared.backup:
            return jsonify(error="Braucht den Verlauf."), 404
        if shared.backup.running:
            return jsonify(error="Ein Backup läuft bereits."), 409
        threading.Thread(target=shared.backup.run, args=("manuell",), daemon=True).start()
        return jsonify(ok=True, started=True)

    @app.post("/api/backup/wake")
    def backup_wake():
        if not shared.backup:
            return jsonify(error="Braucht den Verlauf."), 404
        from .backup import BackupError
        try:
            return jsonify(shared.backup.wake(wait=True))
        except BackupError as e:
            return jsonify(ok=False, message=str(e))

    @app.post("/api/backup/find-mac")
    def backup_find_mac():
        if not shared.backup:
            return jsonify(error="Braucht den Verlauf."), 404
        from .backup import BackupError
        try:
            return jsonify(shared.backup.find_mac())
        except BackupError as e:
            return jsonify(ok=False, message=str(e))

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


class Servers:
    """HTTP (immer) und HTTPS (wenn ein Zertifikat da ist) – HTTPS lässt sich zur Laufzeit an- und abschalten."""

    def __init__(self, app, shared: core.Shared, host: str, port: int):
        self.app, self.shared, self.host, self.port = app, shared, host, port
        self.lock = threading.Lock()
        self.https = None        # (Server, SSLContext)
        self.redirect = None
        self.error = ""

    @staticmethod
    def _serve(srv, name: str) -> None:
        threading.Thread(target=srv.serve_forever, name=name, daemon=True).start()

    def start(self) -> None:
        from werkzeug.serving import make_server
        self._serve(make_server(self.host, self.port, self.app, threaded=True), "webapp")
        log.info("Webapp läuft auf http://%s:%d", self.host, self.port)
        self.sync_https()

    def _redirect_app(self, environ, start_response):
        h = self.shared.cfg["https"]
        port = int(h.get("port", 443))
        qs = environ.get("QUERY_STRING")
        loc = f"https://{h['domain']}{'' if port == 443 else f':{port}'}{environ.get('PATH_INFO', '/')}{'?' + qs if qs else ''}"
        start_response("308 Permanent Redirect", [("Location", loc), ("Content-Length", "0")])
        return [b""]

    def sync_https(self) -> None:
        """An die Einstellungen anpassen: starten, stoppen oder neues Zertifikat laden."""
        from werkzeug.serving import make_server
        tls = self.shared.tls
        want = bool(tls and tls.ready())
        h = self.shared.cfg["https"]
        with self.lock:
            try:
                if want and self.https:
                    tls.reload_into(self.https[1])
                elif want:
                    ctx = tls.ssl_context()
                    srv = make_server(self.host, int(h.get("port", 443)), self.app, threaded=True, ssl_context=ctx)
                    self._serve(srv, "webapp-https")
                    self.https = (srv, ctx)
                    log.info("HTTPS läuft: %s", tls.url())
                    rp = int(h.get("redirect_port") or 0)
                    if rp and not self.redirect:
                        try:
                            self.redirect = make_server(self.host, rp, self._redirect_app, threaded=True)
                            self._serve(self.redirect, "webapp-redirect")
                        except OSError as e:      # Port 80 belegt oder keine Rechte: kein Beinbruch
                            log.info("Umleitung auf Port %d nicht möglich: %s", rp, e)
                elif self.https:
                    for srv in (self.https[0], self.redirect):
                        if srv:
                            threading.Thread(target=srv.shutdown, daemon=True).start()
                    self.https = self.redirect = None
                    log.info("HTTPS ausgeschaltet")
                self.error = ""
            except Exception as e:
                self.error = str(e)
                log.error("HTTPS-Server: %s", e)
            if self.https:
                core.HTTPS_ACTIVE.set()
            else:
                core.HTTPS_ACTIVE.clear()

    def status(self) -> dict:
        return dict(running=bool(self.https), redirect=bool(self.redirect), error=self.error)


def start_web(shared: core.Shared, sp, host: str, port: int) -> Servers:
    app = create_app(shared, sp)
    servers = Servers(app, shared, host, port)
    app.config["SERVERS"] = servers
    shared.servers = servers
    servers.start()
    return servers
