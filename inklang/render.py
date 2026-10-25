"""Zeichnet die Bildschirme (400x300, schwarz/weiß) mit Pillow."""
from __future__ import annotations

import hashlib
import io
import logging
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .model import NowPlaying

log = logging.getLogger(__name__)

W, H = 400, 300
BLACK, WHITE = 0, 255
MARGIN = 12
COVER = 110

_FONT_DIRS = [
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/TTF",
    "/Library/Fonts",
    "C:/Windows/Fonts",
]
_font_cache: dict[tuple[bool, int], ImageFont.FreeTypeFont] = {}


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    key = (bold, size)
    if key not in _font_cache:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        for d in _FONT_DIRS:
            try:
                _font_cache[key] = ImageFont.truetype(f"{d}/{name}", size)
                break
            except OSError:
                continue
        else:
            _font_cache[key] = ImageFont.load_default(size)
    return _font_cache[key]


# --------------------------------------------------------------------- Helfer
def text_w(draw: ImageDraw.ImageDraw, text: str, f) -> int:
    return int(draw.textlength(text, font=f))


def ellipsize(draw, text: str, f, max_w: int) -> str:
    if text_w(draw, text, f) <= max_w:
        return text
    while text and text_w(draw, text + "…", f) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(draw, text: str, f, max_w: int, max_lines: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for i, word in enumerate(words):
        test = f"{cur} {word}".strip()
        if text_w(draw, test, f) <= max_w:
            cur = test
            continue
        if cur:
            lines.append(cur)
        cur = word
        if len(lines) == max_lines - 1:
            cur = " ".join(words[i:])
            break
    if cur:
        lines.append(cur)
    lines = lines[:max_lines]
    return [ellipsize(draw, ln, f, max_w) for ln in lines]


def fmt_ms(ms: int) -> str:
    s = max(0, ms // 1000)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def header(draw, left: str, right: str = "") -> None:
    draw.rectangle((0, 0, W, 26), fill=BLACK)
    draw.text((MARGIN, 13), left, font=font(14, True), fill=WHITE, anchor="lm")
    if right:
        right = ellipsize(draw, right, font(13), W - 2 * MARGIN - text_w(draw, left, font(14, True)) - 16)
        draw.text((W - MARGIN, 13), right, font=font(13), fill=WHITE, anchor="rm")


# ---------------------------------------------------------------------- Cover
COVER_DIR = Path(__file__).resolve().parents[1] / "cache" / "covers"
COVER_STYLE = {"style": "atkinson"}      # wird aus der Konfiguration gesetzt
_cover_cache: dict[str, Image.Image] = {}


def _prepare(img: Image.Image) -> Image.Image:
    """Graustufen für E-Ink vorbereiten: Kontrast strecken, Mitteltöne aufhellen, nachschärfen."""
    img = ImageOps.autocontrast(img, cutoff=1)
    img = img.point(lambda v: int(255 * ((v / 255) ** 0.85)))   # E-Ink-Punkte wirken dunkler als Pixel
    img = ImageEnhance.Contrast(img).enhance(1.15)
    return img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=90, threshold=2))


def atkinson(img: Image.Image) -> Image.Image:
    """Atkinson-Rasterung: klarere Konturen als Floyd-Steinberg, wirkt auf E-Ink wie ein Druck."""
    w, h = img.size
    px = list(img.tobytes())
    out = bytearray(w * h)
    for y in range(h):
        row = y * w
        for x in range(w):
            i = row + x
            old = px[i]
            new = 255 if old >= 128 else 0
            out[i] = new
            e = (old - new) >> 3          # 6 Nachbarn bekommen je 1/8 des Fehlers
            if e:
                if x + 1 < w:
                    px[i + 1] += e
                if x + 2 < w:
                    px[i + 2] += e
                if y + 1 < h:
                    j = i + w
                    if x > 0:
                        px[j - 1] += e
                    px[j] += e
                    if x + 1 < w:
                        px[j + 1] += e
                if y + 2 < h:
                    px[i + 2 * w] += e
    return Image.frombytes("L", (w, h), bytes(out)).convert("1")


def dither_cover(img: Image.Image, size: int = COVER, style: str | None = None) -> Image.Image:
    img = ImageOps.fit(img.convert("L"), (size, size), Image.Resampling.LANCZOS)
    img = _prepare(img)
    return atkinson(img) if (style or COVER_STYLE["style"]) == "atkinson" else img.convert("1")


def _download(url: str) -> bytes:
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    f = COVER_DIR / (hashlib.sha1(url.encode()).hexdigest()[:20] + ".jpg")
    if f.exists():
        return f.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "spotify-eink"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = r.read()
    try:
        f.write_bytes(data)
        files = sorted(COVER_DIR.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
        for old in files[:-300]:          # höchstens 300 Cover aufheben
            old.unlink(missing_ok=True)
    except OSError:
        pass
    return data


def load_cover(url: str | None, size: int = COVER) -> Image.Image | None:
    """Lädt das Album- bzw. Podcast-Cover und rastert es für das E-Ink-Display."""
    if not url:
        return None
    key = f"{url}|{size}|{COVER_STYLE['style']}"
    if key in _cover_cache:
        return _cover_cache[key]
    try:
        img = Image.open(io.BytesIO(_download(url)))
    except Exception as e:  # Netz weg o. ä. – dann eben Platzhalter
        log.warning("Cover konnte nicht geladen werden: %s", e)
        return None
    out = dither_cover(img, size)
    if len(_cover_cache) > 20:
        _cover_cache.clear()
    _cover_cache[key] = out
    return out


def draw_cover_placeholder(draw, x: int, y: int, kind: str) -> None:
    draw.rectangle((x, y, x + COVER - 1, y + COVER - 1), outline=BLACK, width=2)
    cx, cy = x + COVER // 2, y + COVER // 2
    if kind == "episode":  # Mikrofon
        draw.rounded_rectangle((cx - 13, cy - 32, cx + 13, cy + 8), radius=13, fill=BLACK)
        draw.arc((cx - 22, cy - 14, cx + 22, cy + 20), 0, 180, fill=BLACK, width=4)
        draw.line((cx, cy + 20, cx, cy + 32), fill=BLACK, width=4)
        draw.line((cx - 14, cy + 32, cx + 14, cy + 32), fill=BLACK, width=4)
    else:  # Note
        draw.ellipse((cx - 26, cy + 8, cx - 4, cy + 26), fill=BLACK)
        draw.ellipse((cx + 8, cy + 0, cx + 30, cy + 18), fill=BLACK)
        draw.line((cx - 6, cy + 17, cx - 6, cy - 28), fill=BLACK, width=5)
        draw.line((cx + 28, cy + 9, cx + 28, cy - 36), fill=BLACK, width=5)
        draw.polygon([(cx - 8, cy - 30), (cx + 30, cy - 38), (cx + 30, cy - 26), (cx - 8, cy - 18)], fill=BLACK)


# ------------------------------------------------------------- Bildschirme
def render_now_playing(np: NowPlaying, show_cover: bool = True, cover: Image.Image | None = None) -> Image.Image:
    img = Image.new("1", (W, H), WHITE)
    d = ImageDraw.Draw(img)

    if np.kind == "episode":
        label = "PODCAST"
    elif np.kind == "ad":
        label = "WERBUNG"
    else:
        label = "JETZT LÄUFT"
    if not np.is_playing:
        label = "❚❚ PAUSIERT"
    right = " · ".join(p for p in (np.device, datetime.now().strftime("%H:%M")) if p)
    header(d, label, right)

    # Cover + Texte
    top = 36
    tx = MARGIN
    if show_cover:
        if cover is not None:
            img.paste(cover, (MARGIN, top))
            d.rectangle((MARGIN, top, MARGIN + COVER - 1, top + COVER - 1), outline=BLACK)
        else:
            draw_cover_placeholder(d, MARGIN, top, np.kind)
        tx = MARGIN + COVER + 12
    tw = W - tx - MARGIN

    y = top - 2
    for line in wrap(d, np.title, font(21, True), tw, 3 if show_cover else 2):
        d.text((tx, y), line, font=font(21, True), fill=BLACK)
        y += 25
    y += 4
    for line in wrap(d, np.subtitle, font(16), tw, 2):
        d.text((tx, y), line, font=font(16), fill=BLACK)
        y += 20
    if np.album and y < top + COVER - 14:
        d.text((tx, y + 2), ellipsize(d, np.album, font(13), tw), font=font(13), fill=BLACK)

    # Fortschrittsbalken
    by = top + COVER + 12  # 158
    x0, x1 = MARGIN, W - MARGIN
    d.rectangle((x0, by, x1, by + 14), outline=BLACK, width=2)
    if np.duration_ms > 0:
        frac = min(1.0, max(0.0, np.progress_ms / np.duration_ms))
        fill_x = x0 + 3 + int((x1 - x0 - 6) * frac)
        if fill_x > x0 + 3:
            d.rectangle((x0 + 3, by + 3, fill_x, by + 11), fill=BLACK)
    ty = by + 18
    d.text((x0, ty), fmt_ms(np.progress_ms), font=font(13), fill=BLACK)
    d.text((x1, ty), fmt_ms(np.duration_ms), font=font(13), fill=BLACK, anchor="ra")
    remaining = max(0, np.duration_ms - np.progress_ms)
    rest = f"noch {round(remaining / 60000)} Min" if remaining >= 60000 else "unter 1 Min"
    d.text((W // 2, ty), rest, font=font(13, True), fill=BLACK, anchor="ma")

    # Als Nächstes
    qy = 212
    d.line((MARGIN, qy, W - MARGIN, qy), fill=BLACK, width=1)
    d.text((MARGIN, qy + 5), "ALS NÄCHSTES", font=font(12, True), fill=BLACK)
    ry = qy + 24
    if not np.queue:
        d.text((MARGIN, ry), "Warteschlange leer", font=font(14), fill=BLACK)
    for i, q in enumerate(np.queue[:3]):
        y = ry + i * 21
        num = str(i + 1)
        d.rounded_rectangle((MARGIN, y, MARGIN + 16, y + 16), radius=3, fill=BLACK)
        d.text((MARGIN + 8, y + 8), num, font=font(11, True), fill=WHITE, anchor="mm")
        x = MARGIN + 24
        avail = W - MARGIN - x
        title = ellipsize(d, q.title, font(14, True), int(avail * 0.62) if q.subtitle else avail)
        d.text((x, y - 1), title, font=font(14, True), fill=BLACK)
        x += text_w(d, title, font(14, True))
        if q.subtitle and avail - (x - MARGIN - 24) > 30:
            sub = ellipsize(d, " · " + q.subtitle, font(14), W - MARGIN - x)
            d.text((x, y - 1), sub, font=font(14), fill=BLACK)
    return img


def fmt_duration(ms: int) -> str:
    m = int(ms // 60000)
    h, m = divmod(m, 60)
    return f"{h} Std {m} Min" if h else f"{m} Min"


WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
             "November", "Dezember"]


def date_de(now: datetime) -> str:
    return f"{WEEKDAYS_DE[now.weekday()]}, {now.day}. {MONTHS_DE[now.month - 1]}"


def draw_qr(img: Image.Image, data: str, x: int, y: int, max_px: int) -> int:
    """Zeichnet einen QR-Code mit ganzzahliger Modulgröße (scharf auf E-Ink). Gibt die Kantenlänge zurück."""
    try:
        import qrcode
    except ImportError:
        return 0
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(data)
    q.make(fit=True)
    m = q.get_matrix()
    k = max(1, max_px // len(m))
    d = ImageDraw.Draw(img)
    for r, row in enumerate(m):
        for c, on in enumerate(row):
            if on:
                d.rectangle((x + c * k, y + r * k, x + (c + 1) * k - 1, y + (r + 1) * k - 1), fill=BLACK)
    return len(m) * k


def draw_moon(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int) -> None:
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=BLACK)
    o = int(r * 0.55)
    d.ellipse((cx - r + o, cy - r - o // 2, cx + r + o, cy + r - o // 2), fill=WHITE)


def render_sleep(last_title: str | None = None, since: float | None = None, today_ms: int | None = None,
                 qr_url: str | None = None, now: datetime | None = None,
                 news: tuple[int, int] | None = None) -> Image.Image:
    """Leerlauf: Uhrzeit, heute gehört, QR-Code zur Webapp."""
    now = now or datetime.now()
    img = Image.new("1", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    qr_size = 0
    if qr_url:
        qr_size = draw_qr(img, qr_url, W - MARGIN - 122, 30, 122)
    right = W - MARGIN - (qr_size + 14 if qr_size else 0)
    colw = right - MARGIN

    # Uhrzeit groß, Datum darunter
    d.text((MARGIN, 14), now.strftime("%H:%M"), font=font(76, True), fill=BLACK)
    d.text((MARGIN + 2, 104), ellipsize(d, date_de(now), font(17), colw), font=font(17), fill=BLACK)

    # Heute gehört
    d.line((MARGIN, 140, right, 140), fill=BLACK)
    d.text((MARGIN, 150), "Heute gehört", font=font(13), fill=BLACK)
    d.text((MARGIN, 168), fmt_duration(today_ms or 0) if today_ms else "noch nichts", font=font(26, True), fill=BLACK)

    # Warte auf Musik
    draw_moon(d, MARGIN + 11, 222, 10)
    d.text((MARGIN + 30, 222), "Warte auf Musik …", font=font(17), fill=BLACK, anchor="lm")

    if qr_size:
        qx = W - MARGIN - 122 + (122 - qr_size) // 2
        cx = qx + qr_size // 2
        d.text((cx, 30 + qr_size + 8), "Webapp öffnen", font=font(13, True), fill=BLACK, anchor="ma")
        host = qr_url.split("://", 1)[-1].rstrip("/")
        d.text((cx, 30 + qr_size + 26), ellipsize(d, host, font(11), 140), font=font(11), fill=BLACK, anchor="ma")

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
        top = 296 - 20 * len(lines) - 6
        d.line((MARGIN, top, W - MARGIN, top), fill=BLACK)
        for i, (txt, bold) in enumerate(lines):
            d.text((MARGIN, top + 7 + i * 20), ellipsize(d, txt, font(13, bold), W - 2 * MARGIN),
                   font=font(13, bold), fill=BLACK)
    return img


def render_night(now: datetime | None = None, music: tuple[str, str] | None = None) -> Image.Image:
    """Nachtmodus: nur die Uhrzeit (optional klein der laufende Titel)."""
    now = now or datetime.now()
    img = Image.new("1", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    cy = H // 2 - (14 if music else 0)
    d.text((W // 2, cy), now.strftime("%H:%M"), font=font(118, True), fill=BLACK, anchor="mm")
    if music:
        title, artist = music
        line = f"♪ {title}" + (f" – {artist}" if artist else "")
        d.text((W // 2, H - 34), ellipsize(d, line, font(15), W - 2 * MARGIN), font=font(15), fill=BLACK, anchor="mm")
    return img


def render_weekly(r: dict, now: datetime | None = None) -> Image.Image:
    """Sonntags-Rückblick auf die laufende Woche."""
    now = now or datetime.now()
    img = Image.new("1", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    header(d, "DEINE WOCHE", f"KW {r['week']}, {now.strftime('%H:%M')}")
    if not r.get("ms"):
        d.text((W // 2, 140), "Diese Woche", font=font(22, True), fill=BLACK, anchor="mm")
        d.text((W // 2, 170), "noch nichts gehört", font=font(18), fill=BLACK, anchor="mm")
        return img

    # Hörzeit groß – Schrift schrumpft, bis sie links neben die Säulen passt
    big, size = fmt_duration(r["ms"]), 34
    while size > 20 and text_w(d, big, font(size, True)) > 204:
        size -= 1
    d.text((MARGIN, 36 + (34 - size) // 2), big, font=font(size, True), fill=BLACK)
    sub = "gehört"
    if r.get("delta") is not None and abs(r["delta"]) >= 0.01:
        sub += f", {abs(round(r['delta'] * 100))} % {'mehr' if r['delta'] > 0 else 'weniger'} als letzte Woche"
    for i, ln in enumerate(wrap(d, sub, font(13), 196, 2)):
        d.text((MARGIN, 80 + i * 16), ln, font=font(13), fill=BLACK)

    # Mini-Säulen Mo–So
    x0, base, top = 232, 116, 40
    mx = max([v for _, v in r["days"]] + [1])
    for i, (lbl, v) in enumerate(r["days"]):
        x = x0 + i * 22
        h = int((base - top) * v / mx)
        if v:
            d.rectangle((x, base - max(2, h), x + 13, base), fill=BLACK)
        else:
            d.line((x, base, x + 13, base), fill=BLACK)
        d.text((x + 7, base + 4), lbl, font=font(11, i == now.weekday()), fill=BLACK, anchor="ma")

    # Tops
    rows = [("Top-Song", r.get("top_track")), ("Top-Künstler", r.get("top_artist")),
            ("Top-Genre", r.get("top_genre")), ("Neu entdeckt", r.get("discoveries"))]
    y = 144
    d.line((MARGIN, y - 6, W - MARGIN, y - 6), fill=BLACK)
    for label, val in rows:
        if not val:
            continue
        d.text((MARGIN, y + 2), label, font=font(12, True), fill=BLACK)
        d.text((118, y), ellipsize(d, val, font(15), W - MARGIN - 118), font=font(15), fill=BLACK)
        y += 27
    foot = f"{r['plays']} Songs, {r['unique']} verschiedene, {round(r['skip_rate'] * 100)} % übersprungen"
    d.line((MARGIN, 262, W - MARGIN, 262), fill=BLACK)
    d.text((W // 2, 280), ellipsize(d, foot, font(12), W - 2 * MARGIN), font=font(12), fill=BLACK, anchor="mm")
    return img


def render_blank() -> Image.Image:
    """Display ausgeschaltet: komplett weiß (E-Ink hält das ohne Strom)."""
    return Image.new("1", (W, H), WHITE)


def render_message(title: str, detail: str = "") -> Image.Image:
    img = Image.new("1", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    header(d, "INKLANG", datetime.now().strftime("%H:%M"))
    d.text((W // 2, 120), title, font=font(24, True), fill=BLACK, anchor="mm")
    y = 160
    for line in wrap(d, detail, font(15), W - 4 * MARGIN, 4):
        d.text((W // 2, y), line, font=font(15), fill=BLACK, anchor="mm")
        y += 22
    return img
