"""Eigenes Bild dauerhaft auf dem Display (Jetzt-Seite → „Eigenes Bild zeigen“).

Das zuletzt hochgeladene Bild wird gespeichert (verkleinertes Original + fertig gerastertes
400×300-Bild), damit es nach einem Neustart wieder da ist und sich „Füllen“/„Ganz zeigen“
ohne erneutes Hochladen umstellen lässt.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from . import render

log = logging.getLogger(__name__)

DIR = Path(__file__).resolve().parents[1] / "cache"
ORIGINAL = DIR / "picture-original.jpg"
SHOWN = DIR / "picture.png"
MAX_BYTES = 25 * 1024 * 1024
KEEP_PX = 1600            # Original höchstens so groß aufheben


class PictureError(ValueError):
    pass


def _to_display(img: Image.Image, fit: str, style: str) -> Image.Image:
    g = img.convert("L")
    if fit == "fit":        # ganz zeigen, Rest weiß
        g = ImageOps.contain(g, (render.W, render.H), Image.Resampling.LANCZOS)
        canvas = Image.new("L", (render.W, render.H), 255)
        canvas.paste(g, ((render.W - g.width) // 2, (render.H - g.height) // 2))
        g = canvas
    else:                   # füllen, Ränder abschneiden
        g = ImageOps.fit(g, (render.W, render.H), Image.Resampling.LANCZOS)
    g = render._prepare(g)
    return render.atkinson(g) if style == "atkinson" else g.convert("1")


def save_upload(data: bytes, fit: str = "fill", style: str = "atkinson") -> Image.Image:
    if not data:
        raise PictureError("Keine Datei erhalten.")
    if len(data) > MAX_BYTES:
        raise PictureError("Das Bild ist zu groß (höchstens 25 MB).")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise PictureError("Das Format wird nicht unterstützt. JPG, PNG, GIF, WebP oder BMP gehen.") from None
    img = ImageOps.exif_transpose(img)            # Handyfotos richtig herum
    if img.mode in ("RGBA", "LA", "P"):           # Transparenz auf Weiß
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.getchannel("A"))
        img = bg
    img = img.convert("RGB")
    img.thumbnail((KEEP_PX, KEEP_PX), Image.Resampling.LANCZOS)
    DIR.mkdir(parents=True, exist_ok=True)
    img.save(ORIGINAL, "JPEG", quality=92)
    return rerender(fit, style)


def rerender(fit: str = "fill", style: str = "atkinson") -> Image.Image:
    if not ORIGINAL.exists():
        raise PictureError("Noch kein Bild gespeichert.")
    with Image.open(ORIGINAL) as img:
        out = _to_display(img, fit, style)
    tmp = SHOWN.with_suffix(".tmp.png")
    out.save(tmp)
    tmp.replace(SHOWN)
    log.info("Eigenes Bild vorbereitet (%s)", "ganz" if fit == "fit" else "füllend")
    return out


def exists() -> bool:
    return SHOWN.exists()


def stamp() -> float:
    try:
        return SHOWN.stat().st_mtime
    except OSError:
        return 0.0


def load() -> Image.Image | None:
    try:
        with Image.open(SHOWN) as img:
            return img.convert("1")
    except OSError:
        return None
