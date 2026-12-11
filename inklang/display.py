"""Ansteuerung des Waveshare 4.2" E-Ink-Displays (oder PNG-Vorschau)."""
from __future__ import annotations

import importlib
import inspect
import logging
import re
import threading
import time

from PIL import Image, ImageChops

log = logging.getLogger(__name__)


class PreviewDisplay:
    """Speichert statt anzuzeigen ein PNG – zum Testen am PC."""

    partial_ok = True   # Vorschau verhält sich wie ein Display mit Teil-Refresh

    def __init__(self, path: str, size: tuple[int, int] = (400, 300)):
        self.path = path
        self.size = size
        self.last: bytes | None = None
        if size != (400, 300):
            self.partial_ok = False          # wie ein großes Panel ohne Teil-Refresh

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


class NoDisplay(PreviewDisplay):
    """Kein (funktionierendes) Display: Inklang läuft weiter (Webapp, Verlauf, Spotify Connect),
    nur gezeichnet wird nichts. Für model = "none" oder wenn der Treiber nicht startet."""

    partial_ok = False

    def __init__(self, reason: str = ""):
        super().__init__("")
        self.reason = reason

    def show(self, image: Image.Image, force_full: bool = False, quiet: bool = False) -> str | None:
        data = image.tobytes()
        if data == self.last and not force_full:
            return None
        self.last = data
        return "full"


def open_display(cfg: dict):
    """Display laut config.toml öffnen; scheitert der Treiber, ohne Display weiterlaufen."""
    model = str(cfg["display"].get("model", "")).strip()
    if model in ("", "none"):
        log.info("Kein Display eingestellt (display.model = \"none\")")
        return NoDisplay("kein Display eingestellt")
    try:
        return EinkDisplay(cfg)
    except Exception as e:      # noqa: BLE001 – z. B. falsches Board, SPI aus, Treiber fehlt
        log.error("Display %s lässt sich nicht starten (%s: %s) – Inklang läuft ohne Display weiter",
                  model, type(e).__name__, e)
        return NoDisplay(f"{type(e).__name__}: {e}")


class DisplayTimeout(RuntimeError):
    pass


BUSY_TIMEOUT = 30   # Sekunden; ein Voll-Refresh dauert beim 4.2" etwa 4 s


def guard_busy(epd, module, timeout: float | None = None) -> bool:
    """Ersetzt die Warteschleife des Waveshare-Treibers durch eine mit Zeitlimit.

    Der Originaltreiber wartet endlos, solange die BUSY-Leitung "beschäftigt" meldet.
    Bei lockerem Kabel oder falscher Verdrahtung hängt dann das ganze Programm.
    Nur einfache Schleifen der Form ``while digital_read(busy_pin) == N`` werden ersetzt.
    """
    orig = getattr(epd, "ReadBusy", None)
    cfgmod = getattr(module, "epdconfig", None)
    if orig is None or cfgmod is None:
        return False
    try:
        src = inspect.getsource(orig)
    except (OSError, TypeError):
        return False
    m = re.search(r"digital_read\(self\.busy_pin\)\s*==\s*([01])", src)
    if not m or "send_command" in src:
        return False
    busy = int(m.group(1))
    timeout = BUSY_TIMEOUT if timeout is None else timeout

    def read_busy():
        end = time.monotonic() + timeout
        while cfgmod.digital_read(epd.busy_pin) == busy:
            if time.monotonic() > end:
                raise DisplayTimeout(f"Display meldet seit {timeout:.0f} s „beschäftigt“ – Kabel/Stecker prüfen")
            cfgmod.delay_ms(20)

    epd.ReadBusy = read_busy
    return True


# Eigene Treiber für Boards ohne Raspberry-Pi-Pins (spidev + libgpiod), Pins aus [display.pins]
GPIOD_MODELS = {"hd7in5b_gpiod": "epd_ssd1677"}


def fit_image(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Bild (z. B. 400×300) ins Panelformat bringen: gleichmäßig vergrößern, mittig auf Weiß."""
    if image.size == size:
        return image
    s = min(size[0] / image.width, size[1] / image.height)
    w, h = round(image.width * s), round(image.height * s)
    big = image.convert("L").resize((w, h), Image.LANCZOS).point(lambda v: 255 if v >= 128 else 0).convert("1")
    out = Image.new("1", size, 1)
    out.paste(big, ((size[0] - w) // 2, (size[1] - h) // 2))
    return out


def _bw(mask: Image.Image) -> Image.Image:
    """Maske (L, 255 = Farbe) -> 1-Bit-Ebene im Treiberformat (0 = Farbe, 1 = weiß), ohne Rasterung."""
    return mask.point(lambda v: 0 if v >= 128 else 255).convert("1", dither=Image.Dither.NONE)


def planes(image: Image.Image) -> tuple[Image.Image, Image.Image | None]:
    """Bild -> (Schwarz-Ebene, Rot-Ebene oder None).

    1-Bit-Bilder bleiben, wie sie sind. Farbbilder (render_hd: genau Schwarz, Weiß, Rot) werden
    ohne Rasterung geteilt: rot = R hell und G/B dunkel, schwarz = dunkel und nicht rot."""
    if image.mode == "1":
        return image, None
    rgb = image.convert("RGB")
    r, g, b = rgb.split()
    red = ImageChops.multiply(ImageChops.multiply(r.point(lambda v: 255 if v > 128 else 0),
                                                  g.point(lambda v: 255 if v < 110 else 0)),
                              b.point(lambda v: 255 if v < 110 else 0))
    dark = rgb.convert("L").point(lambda v: 255 if v < 128 else 0)
    black = ImageChops.subtract(dark, red)
    return _bw(black), (_bw(red) if red.getbbox() else None)


def mono(image: Image.Image) -> Image.Image:
    """Für Panels ohne Rot: Rot wird Schwarz."""
    black, red = planes(image)
    return black if red is None else ImageChops.logical_and(black, red)


class EinkDisplay:
    def __init__(self, cfg: dict):
        d = cfg["display"]
        if d["model"] in GPIOD_MODELS:
            self.module = importlib.import_module(f".{GPIOD_MODELS[d['model']]}", __package__)
            self.epd = self.module.EPD(d.get("pins"))           # hat ein eigenes Zeitlimit
        else:
            self.module = importlib.import_module(f"waveshare_epd.{d['model']}")
            self.epd = self.module.EPD()
            if not guard_busy(self.epd, self.module):
                log.warning("Warteschleife des Treibers nicht erkannt – ohne Zeitlimit")
        # Panelgröße im Querformat (Waveshare gibt bei manchen Modellen Breite/Höhe vertauscht an)
        pw, ph = int(getattr(self.epd, "width", 400)), int(getattr(self.epd, "height", 300))
        self.size = (max(pw, ph), min(pw, ph))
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
            black, red = planes(image)
            self.epd.display(self.epd.getbuffer(black), self.epd.getbuffer(red or Image.new("1", image.size, 255)))
        else:
            self.epd.display(self.epd.getbuffer(mono(image)))
        self.awake = True
        self.partial_count = 0

    QUIET_FULL_EVERY = 60   # nachts: Voll-Refresh (kurzes Flackern) nur etwa einmal pro Stunde

    def show(self, image: Image.Image, force_full: bool = False, quiet: bool = False) -> str | None:
        """Gibt "full", "partial" oder None (nichts geändert) zurück."""
        if self.rotate:
            image = image.rotate(self.rotate)
        image = fit_image(image, self.size)
        data = image.tobytes()
        if data == self.last and not force_full:
            return None  # nichts geändert -> Display schonen

        limit = self.QUIET_FULL_EVERY if quiet else self.full_every
        partial = (self.partial_ok and self.awake and not force_full
                   and self.partial_count < limit)
        if partial:
            try:
                self.epd.display_Partial(self.epd.getbuffer(mono(image)))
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

    def reset_state(self) -> None:
        """Nach einem Fehler: beim nächsten Bild komplett neu initialisieren."""
        self.awake = False
        self.last = None

    def close(self) -> None:
        try:
            self.sleep()
        except Exception:
            log.exception("Fehler beim Abschalten des Displays")
        if hasattr(self.epd, "close"):
            try:
                self.epd.close()
            except Exception:
                log.exception("Fehler beim Freigeben der Display-Pins")


class AsyncDisplay:
    """Zeichnet in einem eigenen Thread.

    Ein Refresh dauert Sekunden, ein hängendes Display (Kabel) im schlimmsten Fall ewig.
    Die Spotify-Abfrage und damit Webapp-Anzeige, Verlauf und Statistik laufen trotzdem weiter.
    Wartet schon ein Bild, wird es durch das neue ersetzt – gezeichnet wird immer das neueste.
    """

    def __init__(self, disp, on_done=None):
        self.disp = disp
        self.on_done = on_done
        self.error = ""
        self.busy_since = 0.0
        self._jobs: list[tuple] = []
        self._cv = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="display", daemon=True)
        self._thread.start()

    @property
    def partial_ok(self) -> bool:
        return getattr(self.disp, "partial_ok", True)

    @property
    def size(self) -> tuple[int, int]:
        return getattr(self.disp, "size", (400, 300))

    def apply(self, cfg: dict) -> None:
        if hasattr(self.disp, "apply"):
            self.disp.apply(cfg)

    def show(self, image, force_full: bool = False, quiet: bool = False) -> str:
        with self._cv:
            # ein noch wartendes Bild ersetzen; ein dort verlangter Voll-Refresh bleibt erhalten
            force_full = force_full or any(j[0] == "show" and j[2] for j in self._jobs)
            self._jobs = [j for j in self._jobs if j[0] != "show"] + [("show", image, force_full, quiet)]
            self._cv.notify()
        return "queued"

    def sleep(self) -> None:
        with self._cv:
            self._jobs.append(("sleep",))
            self._cv.notify()

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._jobs and not self._stop:
                    self._cv.wait()
                if not self._jobs:
                    return
                job = self._jobs.pop(0)
            self.busy_since = time.time()
            try:
                if job[0] == "show":
                    kind = self.disp.show(job[1], force_full=job[2], quiet=job[3])
                    if self.on_done:
                        self.on_done(kind)
                else:
                    self.disp.sleep()
                if self.error:
                    log.info("Display reagiert wieder")
                self.error = ""
            except Exception as e:
                if str(e) != self.error:
                    log.error("Display-Fehler: %s", e)
                self.error = str(e) or type(e).__name__
                if hasattr(self.disp, "reset_state"):
                    self.disp.reset_state()
            finally:
                self.busy_since = 0.0

    def close(self, timeout: float = 10) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()
        self._thread.join(timeout)
        if self._thread.is_alive():
            log.warning("Display hängt noch – beende ohne Abschalten")
            return
        self.disp.close()
