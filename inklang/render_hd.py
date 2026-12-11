"""Bildschirme für große Panels (880 × 528, z. B. 7,5" HD).

Diese Panels haben keinen Teil-Refresh: ein Bildwechsel dauert über 20 s und flackert. Inklang
zeichnet sie deshalb nur bei Songwechsel, Pause und beim Wechsel in einen anderen Modus. Darum steht
hier nichts, was nach einer Minute veraltet wäre (kein Fortschrittsbalken, keine laufende Uhr) –
dafür mehr über den Song: Cover, Album mit Erscheinungsjahr, Länge, wie oft gehört, Platz im Monat,
Warteschlange und – wenn ein Ort eingestellt ist – das Wetter für heute und die nächsten drei Tage.

„Jetzt läuft“ nutzt das Rot der Dreifarb-Panels als Akzent (Zahlen, Nummern, Höchstwerte, Sonne).
Das Bild ist dann RGB mit genau drei Farben; display.planes() teilt es in Schwarz- und Rot-Ebene.
Auf reinen Schwarzweiß-Panels wird Rot zu Schwarz.
"""
from __future__ import annotations

import math
import time
from datetime import datetime

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from . import render as R
from .model import NowPlaying

W, H = 880, 528
BLACK, WHITE = 0, 255
# Farben für die Jetzt-läuft-Ansicht (RGB); RED muss zu display.planes() passen
K, Wt, RED = (0, 0, 0), (255, 255, 255), (190, 30, 30)
COVER_SMALL = 300          # Cover neben dem Wetter
M = 24                     # Rand
HEAD = 44                  # Kopfzeile
COVER = 432
f = R.font


def _canvas_rgb():
    """RGB-Leinwand ohne Kantenglättung: genau Schwarz, Weiß und Rot, wie das Panel sie zeigt."""
    img = Image.new("RGB", (W, H), Wt)
    d = ImageDraw.Draw(img)
    d.fontmode = "1"
    return img, d


def _header_rgb(d, left: str, right: str = ""):
    d.rectangle((0, 0, W, HEAD), fill=K)
    d.text((M, HEAD // 2), left, font=f(20, True), fill=Wt, anchor="lm")
    if right:
        right = R.ellipsize(d, right, f(18), W - 3 * M - R.text_w(d, left, f(20, True)))
        d.text((W - M, HEAD // 2), right, font=f(18), fill=Wt, anchor="rm")


def _sun_times(d, x, y, day: dict, size: int = 22, right: bool = False) -> int:
    """☀ 7:42 – 16:03 (kleine rote Sonne). Gibt die Breite zurück; right=True: x ist die rechte Kante."""
    from .weather import hm
    if not day or not day.get("sunrise"):
        return 0
    txt = f"{hm(day['sunrise'])} – {hm(day['sunset'])}"
    w = 30 + R.text_w(d, txt, f(size))
    if right:
        x -= w
    _sun(d, x + 12, y + size * .6, 26)
    d.text((x + 30, y), txt, font=f(size), fill=K)
    return w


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
    d.rounded_rectangle((x, y, x + w, y + h), radius=10, outline=BLACK, width=3)
    size = 30
    while size > 20 and R.text_w(d, value, f(size, True)) > w - 28:
        size -= 1
    d.text((x + 14, y + 7), value, font=f(size, True), fill=BLACK)
    d.text((x + 14, y + h - 11), R.ellipsize(d, label, f(17, True), w - 28), font=f(17, True), fill=BLACK,
           anchor="ls")


def _date_short(ts: float) -> str:
    t = datetime.fromtimestamp(ts)
    return f"{t.day}. {R.MONTHS_DE[t.month - 1][:3]}{'.' if len(R.MONTHS_DE[t.month - 1]) > 3 else ''} {t.year}"


def _placeholder(d, x, y, size, kind):
    d.rectangle((x, y, x + size - 1, y + size - 1), outline=K, width=3)
    d.text((x + size // 2, y + size // 2), "Podcast" if kind == "episode" else "♪",
           font=f(round(size * .13) if kind == "episode" else round(size * .37), True), fill=K, anchor="mm")


def _despeckle(img: Image.Image) -> Image.Image:
    """Einzelne lose Punkte entfernen: ein schwarzer Pixel ganz ohne schwarze Nachbarn (und umgekehrt)
    schaltet auf E-Ink nicht sauber durch und wirkt als grauer Schleier."""
    g = img.convert("L")
    nb = g.filter(ImageFilter.Kernel((3, 3), [1, 1, 1, 1, 0, 1, 1, 1, 1], scale=8))   # Mittel der 8 Nachbarn
    gb, nbb = g.tobytes(), nb.tobytes()
    out = bytes(255 if (v == 0 and n == 255) else 0 if (v == 255 and n == 0) else v for v, n in zip(gb, nbb))
    return Image.frombytes("L", g.size, out).convert("1")


_cover_hd: dict[tuple, Image.Image] = {}


def _cover(url: str, size: int) -> Image.Image | None:
    """Cover fürs große Panel: mehr Kontrast, gleiche Rasterung wie sonst, lose Punkte entfernt."""
    key = (url, size, R.COVER_STYLE["style"])
    if key in _cover_hd:
        return _cover_hd[key]
    try:
        import io
        src = Image.open(io.BytesIO(R._download(url)))
    except Exception as e:  # Netz weg o. ä. – dann eben Platzhalter
        R.log.warning("Cover konnte nicht geladen werden: %s", e)
        return None
    out = cover_hd(src, size)
    if len(_cover_hd) > 10:
        _cover_hd.clear()
    _cover_hd[key] = out
    return out


def cover_hd(src: Image.Image, size: int = COVER) -> Image.Image:
    g = ImageOps.fit(src.convert("L"), (size, size), Image.Resampling.LANCZOS)
    g = ImageEnhance.Contrast(R._prepare(g)).enhance(1.25)
    if R.COVER_STYLE["style"] != "atkinson":
        return g.convert("1")
    return _despeckle(R.atkinson(g))


# ------------------------------------------------------------------ Jetzt läuft
def render_now_playing(np: NowPlaying, ex: dict | None = None, show_cover: bool = True) -> Image.Image:
    ex = ex or {}
    wx = ex.get("weather")
    img = Image.new("RGB", (W, H), Wt)
    d = ImageDraw.Draw(img)
    d.fontmode = "1"            # ohne Kantenglättung: genau drei Farben, wie das Panel sie zeigt
    label = {"episode": "PODCAST", "ad": "WERBUNG"}.get(np.kind, "JETZT LÄUFT")
    if not np.is_playing:
        label = "❚❚ PAUSIERT"
    started = (ex.get("now") or datetime.now()).strftime("%H:%M")
    # Kopfzeile wie _header, aber in RGB (dort hieße fill=255 Rot statt Weiß)
    d.rectangle((0, 0, W, HEAD), fill=K)
    d.text((M, HEAD // 2), label, font=f(20, True), fill=Wt, anchor="lm")
    right = " · ".join(p for p in (np.device, f"seit {started}") if p)
    right = R.ellipsize(d, right, f(18), W - 3 * M - R.text_w(d, label, f(20, True)))
    d.text((W - M, HEAD // 2), right, font=f(18), fill=Wt, anchor="rm")

    top = HEAD + 18
    size = COVER_SMALL if wx else COVER
    left_w = size if (show_cover or wx) else 0
    if show_cover:
        cover = ex.get("demo_cover_hd") or (_cover(np.cover_url, size) if np.cover_url else None)
        if cover is not None:
            img.paste(cover.convert("RGB"), (M, top))
            d.rectangle((M, top, M + size - 1, top + size - 1), outline=K, width=3)
        else:
            _placeholder(d, M, top, size, np.kind)
    if wx:
        wy = top + size + 14 if show_cover else top
        _weather(d, M, wy, size, wx)
    tx = M + left_w + 28 if left_w else M
    tw = W - tx - M

    # Titel, Interpret, Album · Jahr · Länge
    y = top - 4
    for ln in R.wrap(d, np.title, f(38, True), tw, 2):
        d.text((tx, y), ln, font=f(38, True), fill=K)
        y += 44
    for ln in R.wrap(d, np.subtitle, f(25), tw, 1):
        d.text((tx, y + 4), ln, font=f(25), fill=K)
        y += 33
    album = np.album if np.kind == "track" else ""
    if album and album.casefold() == np.title.casefold():
        album = "Single"                  # Single: Album heißt wie der Song, nicht doppelt zeigen
    meta = [album, np.year if np.kind == "track" else "",
            R.fmt_ms(np.duration_ms) if np.duration_ms else ""]
    meta = [p for p in meta if p]
    if meta:
        # lieber den Albumtitel kürzen als Jahr und Länge
        tail = "".join(" · " + p for p in meta[1:])
        head = R.ellipsize(d, meta[0], f(20), max(60, tw - R.text_w(d, tail, f(20))))
        d.text((tx, y + 6), R.ellipsize(d, head + tail, f(20), tw), font=f(20), fill=K)
        y += 34

    # Kacheln: wie oft gehört, Platz im Monat, heute …
    facts = ex.get("facts") or {}
    tiles: list[tuple] = []
    if np.kind == "track":
        n = facts.get("plays")
        if n == 0:
            tiles.append(("Neu", "zum ersten Mal", True))
        elif n:
            tiles.append((f"{n}×", "von dir gehört"))
        if facts.get("rank"):
            tiles.append((f"#{facts['rank']}", f"im {facts.get('month') or 'Monat'}"))
        if facts.get("today"):
            tiles.append((f"{facts['today']}× heute", "schon gehört"))
        if facts.get("first") and n:
            tiles.append((_date_short(facts["first"]), "erstes Mal gehört"))
    if (ex.get("today_ms") or 0) >= 60_000:
        tiles.append((R.fmt_duration(ex["today_ms"]), "heute gehört"))
    per_row = 3 if tw >= 480 else 2
    tiles = tiles[:per_row]

    QROW = 50
    nq = min(3, len(np.queue)) or 1
    queue_top = H - 12 - (nq * QROW + 34)
    if tiles:
        th, gap = 78, 10
        n = len(tiles)
        cw = (tw - gap * (per_row - 1)) // per_row if n == per_row else (tw - gap) // 2
        free = queue_top - 12 - y
        if free >= th + 12:
            ty = y + max(12, (free - th) // 2)
            for i, t in enumerate(tiles):
                _fact_rgb(d, tx + i * (cw + gap), ty, cw, th, *t)

    # Als Nächstes
    d.line((tx, queue_top, W - M, queue_top), fill=K, width=3)
    d.text((tx, queue_top + 10), "ALS NÄCHSTES", font=f(17, True), fill=K)
    ry = queue_top + 38
    if not np.queue:
        d.text((tx, ry), "Warteschlange leer", font=f(20), fill=K)
    for i, q in enumerate(np.queue[:3]):
        yy = ry + i * QROW
        d.rounded_rectangle((tx, yy + 2, tx + 28, yy + 30), radius=6, fill=RED)
        d.text((tx + 14, yy + 16), str(i + 1), font=f(18, True), fill=Wt, anchor="mm")
        x = tx + 40
        avail = W - M - x
        d.text((x, yy - 1), R.ellipsize(d, q.title, f(20, True), avail), font=f(20, True), fill=K)
        if q.subtitle:
            d.text((x, yy + 23), R.ellipsize(d, q.subtitle, f(18), avail), font=f(18), fill=K)
    return img


def _fact_rgb(d, x, y, w, h, value: str, label: str, hot: bool = False):
    """Kachel: große rote Zahl, darunter fette schwarze Beschriftung; „hot“ = ganz rot gefüllt."""
    d.rounded_rectangle((x, y, x + w, y + h), radius=10, outline=K, width=3, fill=RED if hot else None)
    size = 34
    while size > 20 and R.text_w(d, value, f(size, True)) > w - 24:
        size -= 1
    d.text((x + 12, y + 8), value, font=f(size, True), fill=Wt if hot else RED)
    d.text((x + 12, y + h - 11), R.ellipsize(d, label, f(17, True), w - 24), font=f(17, True),
           fill=Wt if hot else K, anchor="ls")


# ------------------------------------------------------------------ Wetter
def _cloud(d, cx, cy, s, w=3):
    parts = [(cx - s * .22, cy + s * .02, s * .22), (cx + s * .02, cy - s * .08, s * .30), (cx + s * .26, cy + s * .04, s * .20)]
    base = (cx - s * .42, cy + s * .02, cx + s * .46, cy + s * .24)
    for x, y, r in parts:                      # Umriss: erst größer schwarz, dann innen weiß
        d.ellipse((x - r - w, y - r - w, x + r + w, y + r + w), fill=K)
    d.rounded_rectangle((base[0] - w, base[1] - w, base[2] + w, base[3] + w), radius=s * .11 + w, fill=K)
    for x, y, r in parts:
        d.ellipse((x - r, y - r, x + r, y + r), fill=Wt)
    d.rounded_rectangle(base, radius=s * .11, fill=Wt)


def _sun(d, cx, cy, s):
    r = s * .2
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=RED)
    for k in range(8):
        a = k * math.pi / 4
        d.line((cx + math.cos(a) * r * 1.45, cy + math.sin(a) * r * 1.45,
                cx + math.cos(a) * r * 2.15, cy + math.sin(a) * r * 2.15), fill=RED, width=max(2, int(s * .06)))


def _moon(d, cx, cy, s):
    r = s * .3
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=K)
    d.ellipse((cx - r * .45, cy - r * 1.05, cx + r * 1.45, cy + r * .75), fill=Wt)


def weather_icon(d, code, cx, cy, s, day: bool = True):
    """WMO-Wettercode -> einfaches Symbol (Sonne und Blitz rot, Rest schwarz)."""
    code = int(code if code is not None else 3)
    w = max(2, int(s * .05))
    if code == 0:
        (_sun if day else _moon)(d, cx, cy, s)
    elif code in (1, 2):
        (_sun if day else _moon)(d, cx - s * .16, cy - s * .14, s * .8)
        _cloud(d, cx + s * .06, cy + s * .08, s * .8, w=w)
    elif code == 3:
        _cloud(d, cx, cy - s * .04, s, w=w)
    elif code in (45, 48):
        for i in range(4):
            yy = cy - s * .24 + i * s * .16
            d.line((cx - s * .38 + (i % 2) * s * .08, yy, cx + s * .38 - (i % 2) * s * .08, yy), fill=K, width=w)
    elif code in (71, 73, 75, 77, 85, 86):
        _cloud(d, cx, cy - s * .14, s * .9, w=w)
        for i, dx in enumerate((-.22, 0, .22)):
            x, yy, r = cx + dx * s, cy + s * .3 + (i % 2) * s * .08, s * .05
            d.ellipse((x - r, yy - r, x + r, yy + r), fill=K)
    elif code in (95, 96, 99):
        _cloud(d, cx, cy - s * .14, s * .9, w=w)
        d.line([(cx + s * .04, cy + s * .08), (cx - s * .1, cy + s * .3), (cx + s * .02, cy + s * .3),
                (cx - s * .08, cy + s * .48)], fill=RED, width=w + 1)
    else:                                       # Niesel, Regen, Schauer
        _cloud(d, cx, cy - s * .14, s * .9, w=w)
        for dx in (-.2, 0, .2):
            x = cx + dx * s
            d.line((x, cy + s * .22, x - s * .06, cy + s * .42), fill=K, width=w)


def _deg(v) -> str:
    return f"{round(v)}°" if v is not None else "–"


def _weather(d, x, y, w, wx: dict):
    """Heute groß (Symbol, Temperatur, Wetterlage, Tiefst/Höchst, Regen), darunter drei Tage."""
    from .weather import describe
    d.line((x, y, x + w, y), fill=K, width=3)
    now, today = wx["now"], wx["days"][0]
    weather_icon(d, now.get("code"), x + 34, y + 44, 60, now.get("is_day", True))
    t = _deg(now.get("temp"))
    d.text((x + 74, y + 14), t, font=f(44, True), fill=K)
    tx = x + 74 + R.text_w(d, t, f(44, True)) + 14
    tw = x + w - tx
    d.text((tx, y + 16), R.ellipsize(d, describe(now.get("code")), f(18, True), tw), font=f(18, True), fill=K)
    lo = f"{_deg(today.get('min'))} / "
    d.text((tx, y + 40), lo, font=f(18), fill=K)
    d.text((tx + R.text_w(d, lo, f(18)), y + 40), _deg(today.get("max")), font=f(18, True), fill=RED)
    if today.get("rain"):
        d.text((tx, y + 62), f"{today['rain']} % Regen", font=f(17), fill=K)
    cw = w // 3
    yy = y + 96
    for i, dd in enumerate(wx["days"][1:4]):
        cx = x + i * cw
        weather_icon(d, dd.get("code"), cx + 21, yy + 24, 40)
        d.text((cx + 46, yy), dd.get("day", ""), font=f(17, True), fill=K)
        hi = _deg(dd.get("max"))
        d.text((cx + 46, yy + 22), hi, font=f(17, True), fill=RED)
        d.text((cx + 46 + R.text_w(d, hi, f(17, True)), yy + 22), f" {_deg(dd.get('min'))}", font=f(17), fill=K)


# ------------------------------------------------------------------ Leerlauf
def _week_bars(d, x, y, w, h, days, today_idx, ink=BLACK, paper=WHITE, best=None):
    """Säulen Mo–So mit Beschriftung. best: Farbe für die höchste Säule (z. B. Rot)."""
    mx = max([v for _, v in days] + [1])
    n = len(days)
    bw = (w - (n - 1) * 14) // n
    base = y + h - 24
    for i, (lbl, v) in enumerate(days):
        bx = x + i * (bw + 14)
        hh = int((h - 34) * v / mx)
        if v:
            d.rectangle((bx, base - max(3, hh), bx + bw, base), fill=best if (best is not None and v == mx) else ink)
        else:
            d.line((bx, base, bx + bw, base), fill=ink, width=2)
        if i == today_idx:      # heute: hell auf dunkel statt nur fetter
            tw_ = R.text_w(d, lbl, f(17, True))
            d.rounded_rectangle((bx + bw // 2 - tw_ // 2 - 6, base + 3, bx + bw // 2 + tw_ // 2 + 6, base + 25),
                                radius=5, fill=ink)
        d.text((bx + bw // 2, base + 6), lbl, font=f(17, True), fill=paper if i == today_idx else ink, anchor="ma")


def render_sleep(last_title: str | None = None, since: float | None = None, today_ms: int | None = None,
                 qr_url: str | None = None, now: datetime | None = None, news: tuple[int, int] | None = None,
                 wx: dict | None = None, mixes: list[tuple[str, bool]] | None = None) -> Image.Image:
    """Leerlauf wie am 4,2"-Display: große Uhr, Datum, heute gehört, „Warte auf Musik …“, QR-Code und
    „Zuletzt“ – dazu das Wetter (heute und vier Tage). Ohne Teil-Refresh zeichnet main.py das nur alle
    paar Minuten neu (display.idle_redraw_minutes), die Uhr zeigt die Zeit des letzten Bildwechsels."""
    now = now or datetime.now()
    img = Image.new("RGB", (W, H), Wt)
    d = ImageDraw.Draw(img)
    d.fontmode = "1"
    m = 28
    qr = 0
    if qr_url:
        q = Image.new("1", (160, 160), WHITE)
        qr = R.draw_qr(q, qr_url, 0, 0, 160)
        img.paste(q.convert("RGB"), (W - m - 160, 30))
        cx = W - m - 80
        d.text((cx, 30 + 160 + 10), "Webapp öffnen", font=f(18, True), fill=K, anchor="ma")
        host = qr_url.split("://", 1)[-1].rstrip("/")
        d.text((cx, 30 + 160 + 34), R.ellipsize(d, host, f(17), 200), font=f(17), fill=K, anchor="ma")
        qr = 160
    right = W - m - (qr + 30 if qr else 0)

    # Uhr groß, Datum darunter
    d.text((m - 6, 6), now.strftime("%H:%M"), font=f(150, True), fill=K)
    sw = _sun_times(d, right, 188, (wx or {}).get("days", [None])[0], 22, right=True) if wx else 0
    d.text((m, 182), R.ellipsize(d, R.date_de(now), f(30), right - m - sw - 20), font=f(30), fill=K)

    # heute gehört · Warte auf Musik
    d.line((m, 236, right, 236), fill=K, width=3)
    d.text((m, 248), "Heute gehört", font=f(19), fill=K)
    d.text((m, 272), R.fmt_duration(today_ms) if today_ms else "noch nichts", font=f(40, True), fill=K)
    wt = "Warte auf Musik …"
    x2 = right - R.text_w(d, wt, f(26))
    _moon(d, x2 - 24, 296, 40)
    d.text((x2, 296), wt, font=f(26), fill=K, anchor="lm")

    # Wetter: heute groß, dann vier Tage
    y = 338
    d.line((m, y, W - m, y), fill=K, width=3)
    if wx:
        from .weather import describe
        cur, today = wx["now"], wx["days"][0]
        weather_icon(d, cur.get("code"), m + 40, y + 52, 72, cur.get("is_day", True))
        t = _deg(cur.get("temp"))
        d.text((m + 92, y + 14), t, font=f(58, True), fill=K)
        tx = m + 92 + R.text_w(d, t, f(58, True)) + 16
        x0 = 420
        d.text((tx, y + 18), R.ellipsize(d, describe(cur.get("code")), f(21, True), x0 - tx - 10), font=f(21, True), fill=K)
        lo = f"{_deg(today.get('min'))} / "
        d.text((tx, y + 46), lo, font=f(21), fill=K)
        d.text((tx + R.text_w(d, lo, f(21)), y + 46), _deg(today.get("max")), font=f(21, True), fill=RED)
        if today.get("rain"):
            d.text((tx, y + 74), f"{today['rain']} % Regen", font=f(19), fill=K)
        cw = (W - m - x0) // 4
        for i, dd in enumerate(wx["days"][1:5]):
            cx = x0 + i * cw + cw // 2
            d.text((cx, y + 12), dd.get("day", ""), font=f(19, True), fill=K, anchor="ma")
            weather_icon(d, dd.get("code"), cx, y + 62, 46)
            hi, lo2 = _deg(dd.get("max")), " " + _deg(dd.get("min"))
            sx = cx - (R.text_w(d, hi, f(19, True)) + R.text_w(d, lo2, f(19))) // 2
            d.text((sx, y + 92), hi, font=f(19, True), fill=RED)
            d.text((sx + R.text_w(d, hi, f(19, True)), y + 92), lo2, font=f(19), fill=K)

    # unten: Neues und zuletzt gespielt
    lines = []
    if news and (news[0] or news[1]):
        parts = [f"{news[0]} {'neuer Release' if news[0] == 1 else 'neue Releases'}" if news[0] else None,
                 f"{news[1]} {'neue Folge' if news[1] == 1 else 'neue Folgen'}" if news[1] else None]
        lines.append(("Neu für dich: " + ", ".join(p for p in parts if p), True))
    if last_title:
        last = f"Zuletzt: {last_title}" + (", " + time.strftime("%H:%M", time.localtime(since)) if since else "")
        lines.append((last, False))
    # rechts daneben: ob Release Radar / Discover Weekly gesichert wurde (bis zum nächsten Mittag)
    mix = mixes[0] if mixes else None
    if mix and not lines:
        lines.append(("", False))
    if lines:
        top = H - 14 - 26 * len(lines)
        d.line((m, top - 8, W - m, top - 8), fill=K, width=2)
        rw = 0
        if mix:
            text, ok = mix
            first, fb = lines[0]
            need_left = R.text_w(d, first, f(19, fb)) + 24 if first else 0
            if " (" in text and R.text_w(d, text, f(19, True)) > W - 2 * m - need_left:
                text = text.split(" (")[0]          # wird es eng, die Song-Zahl weglassen
            text = R.ellipsize(d, text, f(19, True), max((W - 2 * m) // 2, W - 2 * m - need_left))
            rw = R.text_w(d, text, f(19, True)) + 24
            d.text((W - m, top), text, font=f(19, True), fill=K if ok else RED, anchor="ra")
        for i, (txt, bold) in enumerate(lines):
            avail = W - 2 * m - (rw if i == 0 else 0)
            d.text((m, top + i * 26), R.ellipsize(d, txt, f(19, bold), avail), font=f(19, bold), fill=K)
    return img


def render_night(now: datetime | None = None, music: tuple[str, str] | None = None,
                 until: str | None = None, wx: dict | None = None) -> Image.Image:
    """Nachtruhe: ruhiges Bild ohne Uhr (die würde ohne Teil-Refresh nicht stimmen), dazu das Wetter
    für morgen – nach Mitternacht für heute – mit Sonnenaufgang."""
    from .weather import describe, hm
    now = now or datetime.now()
    img, d = _canvas_rgb()
    cx = W // 2
    cy = H // 2 - (95 if wx else 50)
    _moon(d, cx, cy - 20, 150)
    d.text((cx, cy + 90), "Gute Nacht", font=f(48, True), fill=K, anchor="mm")
    sub = R.date_de(now) + (f" · Display ruht bis {until} Uhr" if until else "")
    d.text((cx, cy + 145), sub, font=f(21), fill=K, anchor="mm")
    if wx and wx.get("days"):
        after_midnight = now.hour < 12
        day = wx["days"][0] if after_midnight or len(wx["days"]) < 2 else wx["days"][1]
        label = "Heute" if after_midnight else "Morgen"
        y = cy + 190
        d.line((M * 4, y, W - M * 4, y), fill=K, width=2)
        # Symbol | Morgen: Regen | 7° / 2° | Sonne auf 7:42
        parts_w = []
        t1 = f"{label}: {describe(day.get('code'))}"
        hi, lo = _deg(day.get("max")), _deg(day.get("min"))
        t3 = f"Sonnenaufgang {hm(day.get('sunrise'))}" if day.get("sunrise") else ""
        parts_w = [R.text_w(d, t1, f(24, True)), R.text_w(d, hi, f(24, True)) + R.text_w(d, " / " + lo, f(24)),
                   R.text_w(d, t3, f(21)) if t3 else 0]
        gap = 34
        total = 64 + sum(parts_w) + gap * (2 if t3 else 1)
        x = cx - total // 2
        ty = y + 26
        weather_icon(d, day.get("code"), x + 26, ty + 16, 52)
        x += 64
        d.text((x, ty), t1, font=f(24, True), fill=K)
        x += parts_w[0] + gap
        d.text((x, ty), hi, font=f(24, True), fill=RED)
        d.text((x + R.text_w(d, hi, f(24, True)), ty), " / " + lo, font=f(24), fill=K)
        x += parts_w[1] + gap
        if t3:
            d.text((x, ty + 3), t3, font=f(21), fill=K)
    if music:
        title, artist = music
        line = f"♪ {title}" + (f" – {artist}" if artist else "")
        d.text((cx, H - 30), R.ellipsize(d, line, f(20), W - 2 * M), font=f(20), fill=K, anchor="mm")
    return img


def render_weekly(r: dict, now: datetime | None = None) -> Image.Image:
    """Wochen-Rückblick: Hörzeit, Säulen (bester Tag rot), Tops, Kennzahlen."""
    now = now or datetime.now()
    img, d = _canvas_rgb()
    _header_rgb(d, "DEINE WOCHE", f"KW {r['week']}")
    if not r.get("ms"):
        d.text((W // 2, H // 2 - 20), "Diese Woche", font=f(40, True), fill=K, anchor="mm")
        d.text((W // 2, H // 2 + 30), "noch nichts gehört", font=f(28), fill=K, anchor="mm")
        return img

    big, size = R.fmt_duration(r["ms"]), 56
    while size > 30 and R.text_w(d, big, f(size, True)) > 420:
        size -= 2
    d.text((M, HEAD + 20 + (56 - size) // 2), big, font=f(size, True), fill=K)
    d.text((M, HEAD + 92), "gehört", font=f(21), fill=K)
    if r.get("delta") is not None and abs(r["delta"]) >= 0.01:
        up = r["delta"] > 0
        txt = f"{abs(round(r['delta'] * 100))} % {'mehr' if up else 'weniger'} als letzte Woche"
        d.text((M, HEAD + 122), R.ellipsize(d, txt, f(21, True), 420), font=f(21, True), fill=RED if up else K)
    _week_bars(d, 470, HEAD + 20, W - M - 470, 150, r["days"], now.weekday(), ink=K, paper=Wt, best=RED)

    y = HEAD + 196
    d.line((M, y, W - M, y), fill=K, width=2)
    rows = [("Top-Song", r.get("top_track")), ("Top-Künstler", r.get("top_artist")),
            ("Top-Genre", r.get("top_genre")), ("Neu entdeckt", r.get("discoveries"))]
    y += 16
    for label, val in rows:
        if not val:
            continue
        d.text((M, y + 3), label, font=f(17, True), fill=K)
        d.text((200, y), R.ellipsize(d, val, f(22), W - M - 200), font=f(22), fill=K)
        y += 42
    d.line((M, H - 54, W - M, H - 54), fill=K, width=2)
    stats = [(str(r["plays"]), " Songs · "), (str(r["unique"]), " verschiedene · "),
             (f"{round(r['skip_rate'] * 100)} %", " übersprungen")]
    total = sum(R.text_w(d, a, f(19, True)) + R.text_w(d, b, f(19)) for a, b in stats)
    x = W // 2 - total // 2
    for a, b in stats:                      # Zahlen rot, Text schwarz
        d.text((x, H - 39), a, font=f(19, True), fill=RED)
        x += R.text_w(d, a, f(19, True))
        d.text((x, H - 39), b, font=f(19), fill=K)
        x += R.text_w(d, b, f(19))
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
