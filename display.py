"""Ansteuerung des Waveshare 4.2" E-Ink-Displays (oder PNG-Vorschau)."""
from __future__ import annotations

import importlib
import inspect
import logging

from PIL import Image

log = logging.getLogger(__name__)


class PreviewDisplay:
    """Speichert statt anzuzeigen ein PNG – zum Testen am PC."""

    partial_ok = True   # Vorschau verhält sich wie ein Display mit Teil-Refresh

    def __init__(self, path: str):
        self.path = path
        self.last: bytes | None = None

    def show(self, image: Image.Image, force_full: bool = False, quiet: bool = False) -> str | None:
        data = image.tobytes()
        if data == self.last and not force_full:
            return None
        self.last = data
        image.save(self.path)
        log.debug("Vorschau gespeichert: %s", self.path)
        return "full" if force_full else "partial"

    def sleep(self) -> None:
        pass

    def close(self) -> None:
        pass


class EinkDisplay:
    def __init__(self, cfg: dict):
        d = cfg["display"]
        self.module = importlib.import_module(f"waveshare_epd.{d['model']}")
        self.epd = self.module.EPD()
        self.rotate = int(d.get("rotate", 0))
        self.full_every = int(d.get("full_refresh_every", 10))
        self.partial_ok = bool(d.get("partial_refresh", True)) and hasattr(self.epd, "display_Partial")
        # Dreifarb-Modelle (z. B. epd4in2b_V2) erwarten display(schwarz, rot)
        self.two_planes = len(inspect.signature(self.epd.display).parameters) >= 2
        self.awake = False
        self.partial_count = 0
        self.last: bytes | None = None
        log.info("Display %s, Teil-Refresh: %s", d["model"], self.partial_ok)

    def apply(self, cfg: dict) -> None:
        """Einstellungen aus der Webapp live übernehmen."""
        d = cfg["display"]
        self.rotate = int(d.get("rotate", 0))
        self.full_every = int(d.get("full_refresh_every", 10))
        self.partial_ok = bool(d.get("partial_refresh", True)) and hasattr(self.epd, "display_Partial")

    def _full(self, image: Image.Image) -> None:
        self.epd.init()
        if self.two_planes:
            red = Image.new("1", image.size, 255)
            self.epd.display(self.epd.getbuffer(image), self.epd.getbuffer(red))
        else:
            self.epd.display(self.epd.getbuffer(image))
        self.awake = True
        self.partial_count = 0

    QUIET_FULL_EVERY = 60   # nachts: Voll-Refresh (kurzes Flackern) nur etwa einmal pro Stunde

    def show(self, image: Image.Image, force_full: bool = False, quiet: bool = False) -> str | None:
        """Gibt "full", "partial" oder None (nichts geändert) zurück."""
        if self.rotate:
            image = image.rotate(self.rotate)
        data = image.tobytes()
        if data == self.last and not force_full:
            return None  # nichts geändert -> Display schonen

        limit = self.QUIET_FULL_EVERY if quiet else self.full_every
        partial = (self.partial_ok and self.awake and not force_full
                   and self.partial_count < limit)
        if partial:
            try:
                self.epd.display_Partial(self.epd.getbuffer(image))
                self.partial_count += 1
            except Exception:
                log.exception("Teil-Refresh fehlgeschlagen, mache Voll-Refresh")
                partial = False
        if not partial:
            self._full(image)
        self.last = data

        if not self.partial_ok:
            self.sleep()  # Ohne Teil-Refresh nach jedem Bild schlafen legen
        return "partial" if partial else "full"

    def sleep(self) -> None:
        if self.awake:
            self.epd.sleep()
            self.awake = False

    def close(self) -> None:
        try:
            self.sleep()
        except Exception:
            log.exception("Fehler beim Abschalten des Displays")
