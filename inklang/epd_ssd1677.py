"""Treiber für 7,5"-HD-E-Ink-Panels (880 × 528, Controller SSD1677, z. B. HINK-E075A07 / Waveshare
„7.5inch HD e-Paper (B)“) an Boards ohne Raspberry-Pi-Pins, über spidev und libgpiod v2.

Gleiche Schnittstelle wie die Waveshare-Treiber (init, display, getbuffer, sleep), damit
display.EinkDisplay ihn genauso benutzen kann. Pins kommen aus [display.pins] in config.toml,
als Allwinner-Namen (PB1) oder "gpiochipN:Leitung".

Standard (Radxa Cubie A7Z, gleiche Pin-Nummern wie beim Pi):
    RST Pin 11 (PB1) · DC Pin 22 (PL5) · BUSY Pin 18 (PJ25) · PWR Pin 12 (PB5) · SPI1/CS0 /dev/spidev1.0
"""
from __future__ import annotations

import glob
import logging
import time

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 880, 528
DEFAULT_PINS = {"rst": "PB1", "dc": "PL5", "busy": "PJ25", "pwr": "PB5", "spi": "/dev/spidev1.0", "hz": 4_000_000}
BUSY_TIMEOUT = 60           # Sekunden; ein Voll-Refresh dauert bei diesem Panel etwa 23 s


class DisplayTimeout(RuntimeError):
    pass


def find_line(name: str) -> tuple[str, int]:
    """"PB1" oder "gpiochip0:33" -> (Pfad des Chips, Leitung)."""
    import gpiod
    if ":" in name:
        chip, off = name.split(":", 1)
        return (chip if chip.startswith("/dev/") else f"/dev/{chip}"), int(off)
    chips = []
    for path in sorted(glob.glob("/dev/gpiochip*")):
        with gpiod.Chip(path) as c:
            try:
                return path, c.line_offset_from_id(name)
            except (OSError, ValueError):
                pass
            chips.append((c.get_info().num_lines, path))
    if not chips:
        raise RuntimeError("keine /dev/gpiochip* gefunden")
    letter, num = name[1].upper(), int(name[2:])
    chips.sort(reverse=True)                # Allwinner: A–K auf dem großen Chip, ab L auf dem kleinen
    if letter < "L":
        return chips[0][1], (ord(letter) - ord("A")) * 32 + num
    return chips[-1][1], (ord(letter) - ord("L")) * 32 + num


_INVERT = bytes(255 - i for i in range(256))


class EPD:
    width, height = WIDTH, HEIGHT

    def __init__(self, pins: dict | None = None):
        import gpiod
        import spidev
        from gpiod.line import Direction, Value
        self._V = Value
        p = {**DEFAULT_PINS, **(pins or {})}
        self.where = {role: find_line(str(p[role])) for role in ("rst", "dc", "busy", "pwr")}
        by_chip: dict[str, dict] = {}
        for role, (path, off) in self.where.items():
            d = Direction.INPUT if role == "busy" else Direction.OUTPUT
            by_chip.setdefault(path, {})[off] = gpiod.LineSettings(direction=d, output_value=Value.INACTIVE)
        self.req = {path: gpiod.request_lines(path, consumer="inklang-display", config=cfg) for path, cfg in by_chip.items()}
        bus, cs = (int(x) for x in str(p["spi"]).rsplit("spidev", 1)[1].split("."))
        self.spi = spidev.SpiDev()
        self.spi.open(bus, cs)
        self.spi.max_speed_hz = int(p["hz"])
        self.spi.mode = 0
        log.info("SSD1677-Panel: %s, Pins %s", p["spi"],
                 ", ".join(f"{k.upper()} {p[k]}" for k in ("rst", "dc", "busy", "pwr")))

    # ---- Leitungen
    def _set(self, role: str, on: bool):
        path, off = self.where[role]
        self.req[path].set_value(off, self._V.ACTIVE if on else self._V.INACTIVE)

    def _busy(self) -> bool:
        path, off = self.where["busy"]
        return self.req[path].get_value(off) == self._V.ACTIVE

    def ReadBusy(self, timeout: float = BUSY_TIMEOUT):         # noqa: N802 – Name wie bei Waveshare
        end = time.monotonic() + timeout
        while self._busy():                                    # SSD1677: BUSY high = beschäftigt
            if time.monotonic() > end:
                raise DisplayTimeout(f"Display meldet seit {timeout:.0f} s „beschäftigt“ – Kabel/Stecker prüfen")
            time.sleep(0.02)

    def _cmd(self, c: int, *data: int):
        self._set("dc", False)
        self.spi.writebytes([c])
        if data:
            self._set("dc", True)
            self.spi.writebytes(list(data))

    def _bulk(self, buf: bytes):
        self._set("dc", True)
        for i in range(0, len(buf), 4096):
            self.spi.writebytes2(buf[i:i + 4096])

    # ---- wie Waveshare
    def init(self):
        self._set("pwr", True)
        time.sleep(0.05)
        for v, s in ((True, .02), (False, .002), (True, .02)):
            self._set("rst", v)
            time.sleep(s)
        self._cmd(0x12); self.ReadBusy(5)                       # Software-Reset
        self._cmd(0x46, 0xF7); self.ReadBusy(5)
        self._cmd(0x47, 0xF7); self.ReadBusy(5)
        self._cmd(0x0C, 0xAE, 0xC7, 0xC3, 0xC0, 0x40)            # Soft start
        self._cmd(0x01, 0xAF, 0x02, 0x01)                        # 528 Zeilen
        self._cmd(0x11, 0x01)                                    # Datenrichtung
        self._cmd(0x44, 0x00, 0x00, 0x6F, 0x03)                  # x 0 … 879
        self._cmd(0x45, 0xAF, 0x02, 0x00, 0x00)                  # y 527 … 0
        self._cmd(0x3C, 0x01)                                    # Rand
        self._cmd(0x18, 0x80)                                    # interner Temperatursensor
        self._cmd(0x22, 0xB1); self._cmd(0x20); self.ReadBusy(10)
        self._cmd(0x4E, 0x00, 0x00); self._cmd(0x4F, 0xAF, 0x02)
        return 0

    def getbuffer(self, image):
        img = image.convert("1")
        if img.size != (self.width, self.height):
            raise ValueError(f"Bild hat {img.size}, Panel braucht {self.width}×{self.height}")
        return img.tobytes()                                     # 1 = weiß, MSB zuerst

    def display(self, black: bytes, red: bytes | None = None):
        """black/red im getbuffer-Format (0 = Farbe). Das RAM für Rot erwartet 1 = rot, also invertieren."""
        self._cmd(0x4F, 0xAF, 0x02)
        self._cmd(0x24); self._bulk(black)
        self._cmd(0x4F, 0xAF, 0x02)
        self._cmd(0x26); self._bulk(red.translate(_INVERT) if red else bytes(len(black)))
        self._cmd(0x22, 0xC7); self._cmd(0x20)
        self.ReadBusy()

    def Clear(self):                                             # noqa: N802
        self.display(bytes([0xFF]) * (self.width * self.height // 8))

    def sleep(self):
        try:
            self._cmd(0x10, 0x01)                                # Tiefschlaf
            time.sleep(0.1)
        finally:
            self._set("pwr", False)                              # HAT stromlos

    def close(self):
        try:
            self.spi.close()
        finally:
            for r in self.req.values():
                r.release()
