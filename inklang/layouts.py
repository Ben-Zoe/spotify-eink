"""Display-Layouts: Vorlagen und eigene Layouts aus Bausteinen (Seite „Layout“).

Ein Layout ist eine Liste von Bausteinen auf der 400×300-Fläche, jeder mit Position, Größe und ein
paar Optionen. Gezeichnet wird mit denselben Helfern wie bisher (render.py), also mit gleicher
Schrift und Rasterung. „Klassisch“ ist das bisherige Layout und wird unverändert von
render.render_now_playing gezeichnet – wer nichts umstellt, sieht keinen Unterschied.

Eigene Layouts liegen in layouts.json im Projektordner, das aktive steht in den Einstellungen
(display.layout).
"""
from __future__ import annotations

import copy
import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from . import render as R
from .core import APP_DIR
from .model import NowPlaying, QueueItem

log = logging.getLogger(__name__)

W, H = R.W, R.H
BLACK, WHITE = 0, 255
FILE = APP_DIR / "layouts.json"
CLASSIC = "klassisch"

# ------------------------------------------------------------------ Bausteine
# Typ → (Name, Standardgröße w×h, Optionen mit Standardwert)
TEXT_OPTS = {"size": 16, "bold": False, "lines": 2, "align": "links", "invert": False, "overflow": "kuerzen"}
WIDGETS = {
    "kopf":        ("Kopfzeile", (400, 26), {"rechts": "geraet_uhr"}),
    "cover":       ("Cover", (110, 110), {"rahmen": True}),
    "titel":       ("Titel", (250, 54), {**TEXT_OPTS, "size": 21, "bold": True}),
    "interpret":   ("Interpret", (250, 40), dict(TEXT_OPTS)),
    "album":       ("Album", (250, 18), {**TEXT_OPTS, "size": 13, "lines": 1}),
    "fortschritt": ("Fortschritt", (376, 14), {"stil": "rahmen", "invert": False}),
    "zeiten":      ("Zeiten", (376, 16), {"anzeige": "alle", "size": 13, "invert": False}),
    "naechstes":   ("Als Nächstes", (376, 80), {"n": 3, "ueberschrift": True}),
    "uhr":         ("Uhr", (200, 80), {"size": 64, "align": "mitte", "invert": False}),
    "datum":       ("Datum", (240, 20), {"size": 15, "align": "mitte", "invert": False}),
    "gehoert":     ("× gehört", (200, 18), {"size": 13, "align": "links", "invert": False}),
    "heute":       ("Hörzeit heute", (200, 18), {"size": 13, "align": "links", "invert": False}),
    "zustand":     ("Pausiert-Hinweis", (120, 18), {"size": 13, "align": "links", "invert": False}),
    "qr":          ("QR-Code", (80, 80), {}),
    "text":        ("Text", (200, 20), {**TEXT_OPTS, "text": "Inklang", "lines": 1}),
    "linie":       ("Linie", (376, 2), {"farbe": "schwarz"}),
    "flaeche":     ("Fläche", (200, 60), {"farbe": "schwarz", "nur_rahmen": False}),
}
CHOICES = {"align": ("links", "mitte", "rechts"), "overflow": ("kuerzen", "kleiner"), "stil": ("rahmen", "linie"),
           "anzeige": ("alle", "start_ende", "rest"), "rechts": ("geraet_uhr", "uhr", "nichts"),
           "farbe": ("schwarz", "weiss")}
RANGES = {"size": (9, 120), "lines": (1, 6), "n": (1, 3)}

# ------------------------------------------------------------------ Vorlagen
_B = lambda t, x, y, w, h, **o: dict(t=t, x=x, y=y, w=w, h=h, **o)   # noqa: E731
PRESETS = {
    CLASSIC: ("Klassisch", [
        _B("kopf", 0, 0, 400, 26), _B("cover", 12, 36, 110, 110),
        _B("titel", 134, 34, 254, 52, lines=2, overflow="kleiner"), _B("interpret", 134, 90, 254, 20, lines=1),
        _B("album", 134, 114, 254, 18),
        _B("fortschritt", 12, 158, 376, 14), _B("zeiten", 12, 176, 376, 16), _B("linie", 12, 212, 376, 1),
        _B("naechstes", 12, 217, 376, 80)]),
    "gross": ("Großes Cover", [
        _B("cover", 0, 0, 200, 300, rahmen=False), _B("titel", 214, 22, 176, 100, size=24, lines=4),
        _B("interpret", 214, 140, 176, 40, size=17), _B("album", 214, 186, 176, 34, lines=2),
        _B("zustand", 214, 228, 176, 18), _B("fortschritt", 214, 252, 176, 10, stil="linie"),
        _B("zeiten", 214, 268, 176, 16)]),
    "text": ("Nur Text", [
        _B("kopf", 0, 0, 400, 26), _B("titel", 16, 56, 368, 110, size=40, lines=2, align="mitte", overflow="kleiner"),
        _B("interpret", 16, 168, 368, 30, size=22, lines=1, align="mitte"),
        _B("fortschritt", 40, 236, 320, 14), _B("zeiten", 40, 256, 320, 16)]),
    "minimal": ("Minimal", [
        _B("titel", 24, 106, 352, 40, size=26, lines=1, overflow="kleiner"),
        _B("interpret", 24, 144, 352, 24, size=17, lines=1), _B("fortschritt", 24, 184, 352, 4, stil="linie"),
        _B("zustand", 24, 200, 200, 18)]),
    "vollbild": ("Cover-Vollbild", [
        _B("cover", 0, 0, 400, 300, rahmen=False), _B("flaeche", 0, 226, 400, 74),
        _B("titel", 14, 236, 372, 26, size=20, lines=1, invert=True),
        _B("interpret", 14, 262, 372, 20, size=15, lines=1, invert=True),
        _B("fortschritt", 14, 288, 372, 3, stil="linie", invert=True)]),
    "uhr": ("Uhr + Song", [
        _B("uhr", 0, 30, 400, 110, size=88), _B("datum", 0, 146, 400, 20), _B("linie", 40, 186, 320, 1),
        _B("cover", 40, 202, 72, 72), _B("titel", 126, 204, 234, 26, size=18, lines=1),
        _B("interpret", 126, 230, 234, 20, size=15, lines=1), _B("fortschritt", 126, 262, 234, 8)]),
}


def _complete_presets() -> None:
    for k, (name, blocks) in list(PRESETS.items()):
        PRESETS[k] = (name, clean_blocks(blocks))


def clean_blocks(blocks) -> list[dict]:
    """Bausteine aus der Webapp prüfen: nur bekannte Typen, Zahlen begrenzen, Text kürzen."""
    out = []
    for b in (blocks if isinstance(blocks, list) else [])[:60]:
        if not isinstance(b, dict) or b.get("t") not in WIDGETS:
            continue
        _, (dw, dh), opts = WIDGETS[b["t"]]

        def num(k, d, lo, hi):
            try:
                return max(lo, min(hi, int(round(float(b.get(k, d))))))
            except (TypeError, ValueError):
                return d
        c = dict(t=b["t"], x=num("x", 0, -400, 399), y=num("y", 0, -300, 299), w=num("w", dw, 1, 400), h=num("h", dh, 1, 300))
        for k, d in opts.items():
            v = b.get(k, d)
            if isinstance(d, bool):
                v = bool(v)
            elif k in RANGES:
                v = num(k, d, *RANGES[k])
            elif k in CHOICES:
                v = v if v in CHOICES[k] else d
            elif k == "text":
                v = str(v)[:120]
            c[k] = v
        out.append(c)
    return out


_complete_presets()


# ------------------------------------------------------------------ Speichern
class Store:
    def __init__(self, path: Path = FILE):
        self.path = path
        self.lock = threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def custom(self) -> dict:
        return self._load()

    def get(self, lid: str) -> dict | None:
        if lid in PRESETS:
            name, blocks = PRESETS[lid]
            return dict(id=lid, name=name, blocks=copy.deepcopy(blocks), preset=True)
        c = self._load().get(lid)
        return dict(id=lid, preset=False, **c) if c else None

    def all(self) -> list[dict]:
        out = [self.get(k) for k in PRESETS]
        out += [dict(id=k, preset=False, **v) for k, v in sorted(self._load().items(), key=lambda kv: kv[1].get("created", 0))]
        return out

    def save(self, lid: str | None, name: str, blocks) -> str:
        with self.lock:
            data = self._load()
            if not lid or lid in PRESETS or not re.fullmatch(r"[a-z0-9]{6,16}", lid):
                lid = "e" + format(int(time.time() * 1000) % 36 ** 8, "x")
            prev = data.get(lid, {})
            data[lid] = dict(name=(str(name).strip() or "Eigenes Layout")[:40], blocks=clean_blocks(blocks),
                             created=prev.get("created", time.time()), updated=time.time())
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            tmp.replace(self.path)
            return lid

    def delete(self, lid: str) -> bool:
        with self.lock:
            data = self._load()
            if lid not in data:
                return False
            del data[lid]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            tmp.replace(self.path)
            return True


# ------------------------------------------------------------------ Zeichnen
_cover_cache: dict[tuple, Image.Image] = {}


def cover_fit(url: str | None, w: int, h: int, demo: Image.Image | None = None) -> Image.Image | None:
    """Cover auf w×h zugeschnitten und gerastert (zwischengespeichert – Rastern dauert auf dem Pi)."""
    key = (url or ("demo" if demo else None), w, h, R.COVER_STYLE["style"])
    if key[0] is None:
        return None
    if key in _cover_cache:
        return _cover_cache[key]
    try:
        import io
        src = demo if demo is not None else Image.open(io.BytesIO(R._download(url)))
    except Exception as e:
        log.warning("Cover konnte nicht geladen werden: %s", e)
        return None
    g = R._prepare(ImageOps.fit(src.convert("L"), (w, h), Image.Resampling.LANCZOS))
    out = R.atkinson(g) if R.COVER_STYLE["style"] == "atkinson" else g.convert("1")
    if len(_cover_cache) > 24:
        _cover_cache.pop(next(iter(_cover_cache)))
    _cover_cache[key] = out
    return out


def _lines(d, text: str, b: dict) -> tuple:
    size, bold = b.get("size", 16), b.get("bold", False)
    lh = lambda s: int(s * 1.22)                                     # noqa: E731
    max_lines = max(1, min(b.get("lines", 1), b["h"] // max(1, lh(size)) or 1))
    if b.get("overflow") == "kleiner":
        for s in range(size, max(10, size // 2) - 1, -1):      # höchstens auf die Hälfte verkleinern
            f = R.font(s, bold)
            full = R.wrap(d, text, f, b["w"], 99)
            ml = max(1, min(b.get("lines", 1), b["h"] // lh(s) or 1))
            if len(full) <= ml and all(R.text_w(d, ln, f) <= b["w"] for ln in full):
                return f, full, lh(s)
        size = max(10, size // 2)
    f = R.font(size, bold)
    return f, R.wrap(d, text, f, b["w"], max_lines), lh(size)


def _text(d, b: dict, text: str) -> None:
    if not text:
        return
    f, lines, lh = _lines(d, text, b)
    fill = WHITE if b.get("invert") else BLACK
    y = b["y"]
    for ln in lines:
        tw = R.text_w(d, ln, f)
        x = b["x"] + {"mitte": (b["w"] - tw) // 2, "rechts": b["w"] - tw}.get(b.get("align"), 0)
        d.text((x, y), ln, font=f, fill=fill)
        y += lh


def _placeholder(d, b: dict, kind: str) -> None:
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    d.rectangle((x, y, x + w - 1, y + h - 1), outline=BLACK, width=2)
    s = max(10, min(w, h) // 2)
    d.text((x + w // 2, y + h // 2), "♪" if kind != "episode" else "Podcast", font=R.font(s if kind != "episode" else max(10, s // 3), True),
           fill=BLACK, anchor="mm")


def draw_block(img, d, b: dict, np: NowPlaying, ex: dict) -> None:
    b = {**WIDGETS[b["t"]][2], **b}                 # fehlende Optionen mit Standardwerten auffüllen
    t, x, y, w, h = b["t"], b["x"], b["y"], b["w"], b["h"]
    fill = WHITE if b.get("invert") else BLACK
    if t == "kopf":
        d.rectangle((x, y, x + w - 1, y + h - 1), fill=BLACK)
        label = "WERBUNG" if np.kind == "ad" else "PODCAST" if np.kind == "episode" else "JETZT LÄUFT"
        if not np.is_playing:
            label = "❚❚ PAUSIERT"
        f = R.font(max(9, min(14, h - 10)), True)
        d.text((x + 12, y + h // 2), label, font=f, fill=WHITE, anchor="lm")
        right = {"geraet_uhr": " · ".join(p for p in (np.device, ex["now"].strftime("%H:%M")) if p),
                 "uhr": ex["now"].strftime("%H:%M"), "nichts": ""}[b.get("rechts", "geraet_uhr")]
        if right:
            f2 = R.font(max(9, min(13, h - 11)))
            right = R.ellipsize(d, right, f2, w - 36 - R.text_w(d, label, f))
            d.text((x + w - 12, y + h // 2), right, font=f2, fill=WHITE, anchor="rm")
    elif t == "cover":
        img_c = cover_fit(np.cover_url, w, h, ex.get("demo_cover")) if (np.cover_url or ex.get("demo_cover")) else None
        if img_c is not None:
            img.paste(img_c, (x, y))
            if b.get("rahmen", True):
                d.rectangle((x, y, x + w - 1, y + h - 1), outline=BLACK)
        else:
            _placeholder(d, b, np.kind)
    elif t == "titel":
        _text(d, b, np.title)
    elif t == "interpret":
        _text(d, b, np.subtitle)
    elif t == "album":
        _text(d, b, np.album)
    elif t == "text":
        _text(d, b, b.get("text", ""))
    elif t == "fortschritt":
        frac = min(1.0, max(0.0, np.progress_ms / np.duration_ms)) if np.duration_ms else 0
        if b.get("stil") == "linie":
            mid = y + h // 2
            d.rectangle((x, mid, x + w - 1, mid), fill=fill)
            if frac:
                d.rectangle((x, y, x + int((w - 1) * frac), y + h - 1), fill=fill)
        else:
            d.rectangle((x, y, x + w - 1, y + h - 1), outline=fill, width=2 if h >= 8 else 1)
            ins = 3 if h >= 8 else 1
            if frac and h > 2 * ins:
                d.rectangle((x + ins, y + ins, x + ins + int((w - 1 - 2 * ins) * frac), y + h - 1 - ins), fill=fill)
    elif t == "zeiten":
        f, fb = R.font(b.get("size", 13)), R.font(b.get("size", 13), True)
        rem = max(0, np.duration_ms - np.progress_ms)
        rest = f"noch {round(rem / 60000)} Min" if rem >= 60000 else "unter 1 Min"
        mode = b.get("anzeige", "alle")
        if mode in ("alle", "start_ende"):
            d.text((x, y), R.fmt_ms(np.progress_ms), font=f, fill=fill)
            d.text((x + w, y), R.fmt_ms(np.duration_ms), font=f, fill=fill, anchor="ra")
        if mode in ("alle", "rest"):
            d.text((x + w // 2 if mode == "alle" else x, y), rest, font=fb, fill=fill, anchor="ma" if mode == "alle" else "la")
    elif t == "naechstes":
        yy = y
        if b.get("ueberschrift", True):
            d.text((x, yy), "ALS NÄCHSTES", font=R.font(12, True), fill=BLACK)
            yy += 19
        if not np.queue:
            d.text((x, yy), "Warteschlange leer", font=R.font(14), fill=BLACK)
        for i, q in enumerate(np.queue[:b.get("n", 3)]):
            ry = yy + i * 21
            if ry + 16 > y + h:
                break
            d.rounded_rectangle((x, ry, x + 16, ry + 16), radius=3, fill=BLACK)
            d.text((x + 8, ry + 8), str(i + 1), font=R.font(11, True), fill=WHITE, anchor="mm")
            avail = w - 24
            tt = R.ellipsize(d, q.title, R.font(14, True), int(avail * 0.62) if q.subtitle else avail)
            d.text((x + 24, ry - 1), tt, font=R.font(14, True), fill=BLACK)
            sx = x + 24 + R.text_w(d, tt, R.font(14, True))
            if q.subtitle and x + w - sx > 30:
                d.text((sx, ry - 1), R.ellipsize(d, " · " + q.subtitle, R.font(14), x + w - sx), font=R.font(14), fill=BLACK)
    elif t in ("uhr", "datum", "gehoert", "heute", "zustand"):
        if t == "uhr":
            s, bold = ex["now"].strftime("%H:%M"), True
        elif t == "datum":
            s, bold = R.date_de(ex["now"]), False
        elif t == "gehoert":
            p = ex.get("plays")
            s, bold = (f"{p}× von dir gehört" if p else "zum ersten Mal gehört" if p == 0 else ""), False
        elif t == "heute":
            ms = ex.get("today_ms")
            s, bold = (f"Heute {R.fmt_duration(ms)} gehört" if ms else ""), False
        else:
            s, bold = ("❚❚ pausiert" if not np.is_playing else ""), True
        if s:
            f = R.font(b.get("size", 13), bold)
            while b.get("size", 13) > 9 and R.text_w(d, s, f) > w and f.size > 9:
                f = R.font(f.size - 1, bold)
            ax = {"mitte": (x + w // 2, "m"), "rechts": (x + w, "r")}.get(b.get("align"), (x, "l"))
            d.text((ax[0], y + h // 2), s, font=f, fill=fill, anchor=ax[1] + "m")
    elif t == "qr":
        url = ex.get("qr")
        if url:
            n = R.draw_qr(img, url, x, y, min(w, h))
            if not n:
                d.rectangle((x, y, x + w - 1, y + h - 1), outline=BLACK)
    elif t in ("linie", "flaeche"):
        c = WHITE if b.get("farbe") == "weiss" else BLACK
        if b.get("nur_rahmen"):
            d.rectangle((x, y, x + w - 1, y + h - 1), outline=c, width=2)
        else:
            d.rectangle((x, y, x + w - 1, y + max(1, h) - 1), fill=c)


def draw_layout(blocks: list[dict], np: NowPlaying, ex: dict | None = None) -> Image.Image:
    blocks = [b for b in blocks if b.get("t") in WIDGETS]
    ex = {"now": datetime.now(), **(ex or {})}
    img = Image.new("1", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    for b in blocks:
        try:
            draw_block(img, d, b, np, ex)
        except Exception:
            log.exception("Baustein %s konnte nicht gezeichnet werden", b.get("t"))
    return img


def render(layout_id: str, store: Store, np: NowPlaying, ex: dict | None = None, show_cover: bool = True) -> Image.Image:
    """Bild für „läuft gerade“ im gewählten Layout. Klassisch = bisheriger Code, unverändert."""
    lay = store.get(layout_id) if layout_id and layout_id != CLASSIC else None
    if not lay:
        cover = R.load_cover(np.cover_url) if show_cover else None
        return R.render_now_playing(np, show_cover, cover)
    return draw_layout(lay["blocks"], np, ex)


# ------------------------------------------------------------------ Beispieldaten für die Vorschau
def demo_cover() -> Image.Image:
    img = Image.new("L", (300, 300), 40)
    d = ImageDraw.Draw(img)
    for i in range(300):
        d.line((0, i, 300, i), fill=int(40 + 180 * i / 300))
    d.ellipse((150, 30, 270, 150), fill=235)
    d.polygon([(0, 300), (0, 210), (90, 150), (170, 220), (240, 170), (300, 210), (300, 300)], fill=25)
    return img


_Q = [QueueItem("Feuer und Beton", "Rosa Riviera"), QueueItem("Folge 16: Welle ohne Ende", "Kopf frei", "episode"),
      QueueItem("Sonne für immer", "Sora & Pike")]
SAMPLES = {
    "song": NowPlaying("track", "demo", "Sonne und Beton", "Hafenklang", "Spiegel für immer", 97_000, 191_000, True,
                       device="Inklang", queue=_Q),
    "lang": NowPlaying("track", "demo2", "Ein wirklich sehr langer Songtitel, der garantiert nicht in eine Zeile passt (Extended Club Mix)",
                       "Rosa Riviera, Sora & Pike, Nordlicht Kollektiv, MC Kiezkind", "Das Album mit dem ebenso langen Namen – Deluxe Edition",
                       61_000, 412_000, True, device="DESKTOP-BEN", queue=_Q),
    "podcast": NowPlaying("episode", "demo3", "Folge 16: Welle ohne Ende", "Kopf frei", "", 1_234_000, 3_480_000, True,
                          device="Pixel 10 Pro XL", queue=_Q[1:]),
    "ohne_cover": NowPlaying("track", "demo4", "Sonne und Beton", "Hafenklang", "Spiegel für immer", 97_000, 191_000, True,
                             device="Inklang", queue=_Q),
    "pausiert": NowPlaying("track", "demo5", "Sonne und Beton", "Hafenklang", "Spiegel für immer", 97_000, 191_000, False,
                           device="Inklang", queue=_Q),
}
SAMPLE_NAMES = {"live": "Laufender Song", "song": "Beispiel-Song", "lang": "Langer Titel", "podcast": "Podcast",
                "ohne_cover": "Ohne Cover", "pausiert": "Pausiert"}


def extras(shared, np: NowPlaying | None) -> dict:
    """Zusatzwerte für Bausteine: „× gehört“, Hörzeit heute, QR-Adresse."""
    from .core import webapp_url
    ex = {"now": datetime.now(), "qr": webapp_url(shared.cfg) if shared.cfg["web"]["enabled"] else None}
    if shared.history is not None:
        try:
            ex["today_ms"] = shared.history.today_ms()
        except Exception:
            pass
    if np is not None and np.kind == "track" and np.item_id and shared.stats is not None:
        cache = getattr(shared, "_facts_cache", None)
        if not cache or cache[0] != np.item_id or time.time() - cache[2] > 600:
            try:
                cache = (np.item_id, shared.stats.track_facts(np.item_id), time.time())
            except Exception:
                cache = (np.item_id, {}, time.time())
            shared._facts_cache = cache
        ex["facts"] = cache[1] or {}
        ex["plays"] = ex["facts"].get("plays")
    return ex


def widget_schema() -> dict:
    return {k: dict(name=n, w=s[0], h=s[1], opts=o) for k, (n, s, o) in WIDGETS.items()}
