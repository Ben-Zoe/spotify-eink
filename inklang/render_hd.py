"""Bildschirme für große Panels (880 × 528, z. B. 7,5" HD).

Diese Panels haben keinen Teil-Refresh: ein Bildwechsel dauert über 20 s und flackert. Inklang
zeichnet sie deshalb nur bei Songwechsel, Pause und beim Wechsel in einen anderen Modus. Darum steht
hier nichts, was nach einer Minute veraltet wäre (kein Fortschrittsbalken, keine laufende Uhr) –
dafür mehr über den Song: großes Cover, Album, Länge, wie oft gehört, Platz im Monat, Warteschlange.
"""
from __future__ import annotations

import time
from datetime import datetime

from PIL import Image, ImageDraw

from . import render as R
from .model import NowPlaying

W, H = 880, 528
BLACK, WHITE = 0, 255
M = 24                     # Rand
HEAD = 44                  # Kopfzeile
COVER = 432
f = R.font


def _canvas():
    img = Image.new("1", (W, H), WHITE)
    return img, ImageDraw.Draw(img)


def _header(d, left: str, right: str = ""):
    d.rectangle((0, 0, W, HEAD), fill=BLACK)
    d.text((M, HEAD // 2), left, font=f(20, True), fill=WHITE, anchor="lm")
    if right:
        right = R.ellipsize(d, right, f(18), W - 3 * M - R.text_w(d, left, f(20, True)))
        d.text((W - M, HEAD // 2), right, font=f(18), fill=WHITE, anchor="rm")


def _lines(d, x, y, text, fnt, width, max_lines, gap=4):
    for ln in R.wrap(d, text, fnt, width, max_lines):
        d.text((x, y), ln, font=fnt, fill=BLACK)
        y += fnt.size + gap
    return y


def _fact(d, x, y, w, h, value: str, label: str):
    """Kachel mit großer Zahl und kleiner Beschriftung (wie die Kacheln auf der Bühne)."""
    d.rounded_rectangle((x, y, x + w, y + h), radius=10, outline=BLACK, width=2)
    size = 27
    while size > 18 and R.text_w(d, value, f(size, True)) > w - 24:
        size -= 1
    d.text((x + 14, y + 8), value, font=f(size, True), fill=BLACK)
    d.text((x + 14, y + h - 12), R.ellipsize(d, label, f(16), w - 28), font=f(16), fill=BLACK, anchor="ls")


def _date_short(ts: float) -> str:
    t = datetime.fromtimestamp(ts)
    return f"{t.day}. {R.MONTHS_DE[t.month - 1][:3]}{'.' if len(R.MONTHS_DE[t.month - 1]) > 3 else ''} {t.year}"


def _placeholder(d, x, y, size, kind):
    d.rectangle((x, y, x + size - 1, y + size - 1), outline=BLACK, width=3)
    d.text((x + size // 2, y + size // 2), "Podcast" if kind == "episode" else "♪",
           font=f(56 if kind == "episode" else 160, True), fill=BLACK, anchor="mm")


# ------------------------------------------------------------------ Jetzt läuft
def render_now_playing(np: NowPlaying, ex: dict | None = None, show_cover: bool = True) -> Image.Image:
    ex = ex or {}
    img, d = _canvas()
    label = {"episode": "PODCAST", "ad": "WERBUNG"}.get(np.kind, "JETZT LÄUFT")
    if not np.is_playing:
        label = "❚❚ PAUSIERT"
    started = (ex.get("now") or datetime.now()).strftime("%H:%M")
    _header(d, label, " · ".join(p for p in (np.device, f"seit {started}") if p))

    top = HEAD + 22
    tx = M
    if show_cover:
        cover = R.load_cover(np.cover_url, COVER) if np.cover_url else None
        if cover is not None:
            img.paste(cover, (M, top))
            d.rectangle((M, top, M + COVER - 1, top + COVER - 1), outline=BLACK, width=2)
        else:
            _placeholder(d, M, top, COVER, np.kind)
        tx = M + COVER + 28
    tw = W - tx - M

    # Titel, Interpret, Album
    y = _lines(d, tx, top - 4, np.title, f(38, True), tw, 3 if show_cover else 2, gap=6)
    y = _lines(d, tx, y + 6, np.subtitle, f(25), tw, 2, gap=4)
    meta = [p for p in (np.album if np.kind == "track" else "", R.fmt_ms(np.duration_ms) if np.duration_ms else "") if p]
    if meta:
        d.text((tx, y + 6), R.ellipsize(d, " · ".join(meta), f(19), tw), font=f(19), fill=BLACK)
        y += 6 + 19 + 4

    # Kacheln: wie oft gehört, Platz im Monat, seit wann / heute
    facts = ex.get("facts") or {}
    tiles = []
    if np.kind == "track":
        n = facts.get("plays")
        if n == 0:
            tiles.append(("Neu", "zum ersten Mal"))
        elif n:
            tiles.append((f"{n}×", "von dir gehört"))
        if facts.get("rank"):
            tiles.append((f"#{facts['rank']}", f"im {facts.get('month') or 'Monat'}"))
        if facts.get("first") and n:
            tiles.append((_date_short(facts["first"]), "erstes Mal gehört"))
        if facts.get("today"):
            tiles.append((f"{facts['today']}× heute", "schon gehört"))
    if (ex.get("today_ms") or 0) >= 60_000 and len(tiles) < 4:
        tiles.append((R.fmt_duration(ex["today_ms"]), "heute gehört"))
    tiles = tiles[:4]

    QROW = 30
    queue_top = top + COVER - (3 * QROW + 32) if show_cover else 330
    if tiles:
        ty, th, gap = y + 18, 62, 10
        rows = min((len(tiles) + 1) // 2, max(0, (queue_top - 14 - ty + gap) // (th + gap)))
        tiles = tiles[:rows * 2]
        cw = (tw - gap) // 2
        for i, (v, l) in enumerate(tiles):
            _fact(d, tx + (i % 2) * (cw + gap), ty + (i // 2) * (th + gap), cw, th, v, l)

    # Als Nächstes
    qy = queue_top
    d.line((tx, qy, W - M, qy), fill=BLACK, width=2)
    d.text((tx, qy + 10), "ALS NÄCHSTES", font=f(16, True), fill=BLACK)
    ry = qy + 36
    if not np.queue:
        d.text((tx, ry), "Warteschlange leer", font=f(19), fill=BLACK)
    for i, q in enumerate(np.queue[:3]):
        yy = ry + i * QROW
        d.rounded_rectangle((tx, yy, tx + 24, yy + 24), radius=5, fill=BLACK)
        d.text((tx + 12, yy + 12), str(i + 1), font=f(15, True), fill=WHITE, anchor="mm")
        x = tx + 34
        avail = W - M - x
        title = R.ellipsize(d, q.title, f(19, True), int(avail * 0.62) if q.subtitle else avail)
        d.text((x, yy + 1), title, font=f(19, True), fill=BLACK)
        x += R.text_w(d, title, f(19, True))
        if q.subtitle and W - M - x > 40:
            d.text((x, yy + 1), R.ellipsize(d, " · " + q.subtitle, f(19), W - M - x), font=f(19), fill=BLACK)
    return img


# ------------------------------------------------------------------ Leerlauf
def _week_bars(d, x, y, w, h, days, today_idx):
    """Säulen Mo–So mit Beschriftung."""
    mx = max([v for _, v in days] + [1])
    n = len(days)
    bw = (w - (n - 1) * 14) // n
    base = y + h - 24
    for i, (lbl, v) in enumerate(days):
        bx = x + i * (bw + 14)
        hh = int((h - 34) * v / mx)
        if v:
            d.rectangle((bx, base - max(3, hh), bx + bw, base), fill=BLACK)
        else:
            d.line((bx, base, bx + bw, base), fill=BLACK, width=2)
        d.text((bx + bw // 2, base + 6), lbl, font=f(15, i == today_idx), fill=BLACK, anchor="ma")


def render_sleep(last_title: str | None = None, since: float | None = None, today_ms: int | None = None,
                 qr_url: str | None = None, now: datetime | None = None, news: tuple[int, int] | None = None,
                 week: dict | None = None) -> Image.Image:
    """Leerlauf ohne laufende Uhr: Datum, heute gehört, die Woche als Säulen, QR-Code zur Webapp."""
    now = now or datetime.now()
    img, d = _canvas()
    _header(d, "INKLANG", f"Stand {now.strftime('%H:%M')}")

    qr = 0
    if qr_url:
        qr = R.draw_qr(img, qr_url, W - M - 170, HEAD + 26, 170)
        cx = W - M - 170 + 85
        d.text((cx, HEAD + 26 + qr + 10), "Webapp öffnen", font=f(17, True), fill=BLACK, anchor="ma")
        host = qr_url.split("://", 1)[-1].rstrip("/")
        d.text((cx, HEAD + 26 + qr + 34), R.ellipsize(d, host, f(15), 200), font=f(15), fill=BLACK, anchor="ma")
    right = W - M - (200 if qr else 0)

    d.text((M, HEAD + 22), R.date_de(now), font=f(40, True), fill=BLACK)
    d.text((M, HEAD + 84), "Heute gehört", font=f(19), fill=BLACK)
    d.text((M, HEAD + 108), R.fmt_duration(today_ms) if today_ms else "noch nichts", font=f(52, True), fill=BLACK)

    if week and week.get("days"):
        wy = HEAD + 190
        d.text((M, wy), "Diese Woche" + (f" · {R.fmt_duration(week['ms'])}" if week.get("ms") else ""),
               font=f(19, True), fill=BLACK)
        _week_bars(d, M, wy + 30, right - M - 20, 150, week["days"], now.weekday())

    lines = []
    if news and (news[0] or news[1]):
        parts = [f"{news[0]} {'neuer Release' if news[0] == 1 else 'neue Releases'}" if news[0] else None,
                 f"{news[1]} {'neue Folge' if news[1] == 1 else 'neue Folgen'}" if news[1] else None]
        lines.append(("Neu für dich: " + ", ".join(p for p in parts if p), True))
    if last_title:
        last = f"Zuletzt: {last_title}"
        if since:
            last += ", " + time.strftime("%H:%M", time.localtime(since))
        lines.append((last, False))
    if lines:
        top = H - 16 - 28 * len(lines)
        d.line((M, top - 10, W - M, top - 10), fill=BLACK, width=2)
        for i, (txt, bold) in enumerate(lines):
            d.text((M, top + i * 28), R.ellipsize(d, txt, f(19, bold), W - 2 * M), font=f(19, bold), fill=BLACK)
    return img


def render_night(now: datetime | None = None, music: tuple[str, str] | None = None,
                 until: str | None = None) -> Image.Image:
    """Nachtruhe: ruhiges Bild ohne Uhr (die würde ohne Teil-Refresh nicht stimmen)."""
    now = now or datetime.now()
    img, d = _canvas()
    cx, cy = W // 2, H // 2 - 50
    R.draw_moon(d, cx, cy - 20, 70)
    d.text((cx, cy + 90), "Gute Nacht", font=f(48, True), fill=BLACK, anchor="mm")
    sub = R.date_de(now) + (f" · Display ruht bis {until} Uhr" if until else "")
    d.text((cx, cy + 145), sub, font=f(21), fill=BLACK, anchor="mm")
    if music:
        title, artist = music
        line = f"♪ {title}" + (f" – {artist}" if artist else "")
        d.text((cx, H - 40), R.ellipsize(d, line, f(20), W - 2 * M), font=f(20), fill=BLACK, anchor="mm")
    return img


def render_weekly(r: dict, now: datetime | None = None) -> Image.Image:
    """Wochen-Rückblick: Hörzeit, Säulen, Tops, Kennzahlen."""
    now = now or datetime.now()
    img, d = _canvas()
    _header(d, "DEINE WOCHE", f"KW {r['week']}")
    if not r.get("ms"):
        d.text((W // 2, H // 2 - 20), "Diese Woche", font=f(40, True), fill=BLACK, anchor="mm")
        d.text((W // 2, H // 2 + 30), "noch nichts gehört", font=f(28), fill=BLACK, anchor="mm")
        return img

    big, size = R.fmt_duration(r["ms"]), 56
    while size > 30 and R.text_w(d, big, f(size, True)) > 420:
        size -= 2
    d.text((M, HEAD + 20 + (56 - size) // 2), big, font=f(size, True), fill=BLACK)
    sub = "gehört"
    if r.get("delta") is not None and abs(r["delta"]) >= 0.01:
        sub += f", {abs(round(r['delta'] * 100))} % {'mehr' if r['delta'] > 0 else 'weniger'} als letzte Woche"
    _lines(d, M, HEAD + 92, sub, f(19), 400, 2)
    _week_bars(d, 470, HEAD + 20, W - M - 470, 150, r["days"], now.weekday())

    y = HEAD + 196
    d.line((M, y, W - M, y), fill=BLACK, width=2)
    rows = [("Top-Song", r.get("top_track")), ("Top-Künstler", r.get("top_artist")),
            ("Top-Genre", r.get("top_genre")), ("Neu entdeckt", r.get("discoveries"))]
    y += 16
    for label, val in rows:
        if not val:
            continue
        d.text((M, y + 3), label, font=f(17, True), fill=BLACK)
        d.text((200, y), R.ellipsize(d, val, f(22), W - M - 200), font=f(22), fill=BLACK)
        y += 42
    foot = f"{r['plays']} Songs · {r['unique']} verschiedene · {round(r['skip_rate'] * 100)} % übersprungen"
    d.line((M, H - 54, W - M, H - 54), fill=BLACK, width=2)
    d.text((W // 2, H - 28), R.ellipsize(d, foot, f(19), W - 2 * M), font=f(19), fill=BLACK, anchor="mm")
    return img


def render_blank() -> Image.Image:
    return Image.new("1", (W, H), WHITE)


def render_message(title: str, detail: str = "") -> Image.Image:
    img, d = _canvas()
    _header(d, "INKLANG", datetime.now().strftime("%H:%M"))
    d.text((W // 2, H // 2 - 50), title, font=f(40, True), fill=BLACK, anchor="mm")
    y = H // 2 + 10
    for line in R.wrap(d, detail, f(22), W - 6 * M, 4):
        d.text((W // 2, y), line, font=f(22), fill=BLACK, anchor="mm")
        y += 32
    return img
