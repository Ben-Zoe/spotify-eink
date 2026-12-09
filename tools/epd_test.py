#!/usr/bin/env python3
"""Testbild für ein 7,5"-HD-E-Ink-Panel (880 × 528, Controller SSD1677) an einem Nicht-Pi-Board,
angesteuert über spidev und libgpiod. Gedacht für den Radxa Cubie A7Z mit Waveshare-Treiber-HAT.

    python3 tools/epd_test.py              # Pins anzeigen, Testbild zeichnen, Display schlafen legen
    python3 tools/epd_test.py --pins       # nur prüfen, ob die Pins gefunden werden
    python3 tools/epd_test.py --clear      # Display weiß machen
    sudo python3 tools/epd_test.py --probe # Fehlersuche: Pins im Kernel prüfen, BUSY bei jedem Schritt messen
    python3 tools/epd_test.py --loop       # SPI-Test: Pin 19 per Kabel mit Pin 21 verbinden (DIN vorher abziehen)
    python3 tools/epd_test.py --bench      # Refresh-Dauer messen: normal und schneller Modus, je 2×
    python3 tools/epd_test.py --modes      # Anzeigemodi des Controllers vergleichen (Flackern, Rot-Durchgang)

Standard-Pins (gleiche Pin-Nummern wie beim Raspberry Pi):
    RST Pin 11 (PB1) · DC Pin 22 (PL5) · BUSY Pin 18 (PJ25) · PWR Pin 12 (PB5) · CS über /dev/spidev1.0 (Pin 24)
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime

W, H = 880, 528

try:
    import gpiod
    from gpiod.line import Direction, Value
except ImportError:
    sys.exit("python3-libgpiod (Version 2) fehlt: sudo apt-get install python3-libgpiod")
try:
    import spidev
except ImportError:
    sys.exit("python3-spidev fehlt: sudo apt-get install python3-spidev")


def find_line(name: str):
    """Pin wie "PB1" finden: zuerst über den Namen der Leitung, sonst nach Allwinner-Schema berechnen
    (A–K auf dem großen Chip, ab L auf dem kleinen R-Chip, je 32 Leitungen pro Buchstabe)."""
    import glob
    chips = []
    for path in sorted(glob.glob("/dev/gpiochip*")):
        with gpiod.Chip(path) as c:
            info = c.get_info()
            try:
                return path, c.line_offset_from_id(name), "Name"
            except (OSError, ValueError):
                pass
            chips.append((info.num_lines, path, info.label))
    if not chips:
        raise SystemExit("Keine /dev/gpiochip* gefunden")
    letter, num = name[1].upper(), int(name[2:])
    chips.sort(reverse=True)                 # großer Chip zuerst
    main, small = chips[0], chips[-1]
    if letter < "L":
        return main[1], (ord(letter) - ord("A")) * 32 + num, f"berechnet ({main[2]})"
    return small[1], (ord(letter) - ord("L")) * 32 + num, f"berechnet ({small[2]})"


class Pins:
    def __init__(self, names: dict[str, str]):
        self.where = {k: find_line(v) for k, v in names.items()}
        self.names = names
        by_chip: dict[str, dict] = {}
        for role, (path, off, _) in self.where.items():
            d = Direction.INPUT if role == "busy" else Direction.OUTPUT
            by_chip.setdefault(path, {})[off] = gpiod.LineSettings(direction=d, output_value=Value.INACTIVE)
        self.req = {p: gpiod.request_lines(p, consumer="inklang-epd", config=cfg) for p, cfg in by_chip.items()}

    def show(self):
        for role, (path, off, how) in self.where.items():
            print(f"  {role.upper():4} {self.names[role]:5} -> {path} Leitung {off} ({how})")

    def set(self, role: str, on: bool):
        path, off, _ = self.where[role]
        self.req[path].set_value(off, Value.ACTIVE if on else Value.INACTIVE)

    def get(self, role: str) -> bool:
        path, off, _ = self.where[role]
        return self.req[path].get_value(off) == Value.ACTIVE

    def close(self):
        for r in self.req.values():
            r.release()


class EPD:
    def __init__(self, pins: Pins, dev: str, hz: int):
        self.p = pins
        bus, cs = (int(x) for x in dev.rsplit("spidev", 1)[1].split("."))
        self.spi = spidev.SpiDev()
        self.spi.open(bus, cs)
        self.spi.max_speed_hz = hz
        self.spi.mode = 0

    def cmd(self, c: int, *data: int):
        self.p.set("dc", False)
        self.spi.writebytes([c])
        if data:
            self.p.set("dc", True)
            self.spi.writebytes(list(data))

    def data_bulk(self, buf: bytes):
        self.p.set("dc", True)
        for i in range(0, len(buf), 4096):
            self.spi.writebytes2(buf[i:i + 4096])

    def wait(self, what: str, timeout: float = 40):
        t = time.monotonic()
        while self.p.get("busy"):                   # SSD1677: BUSY = high, solange er arbeitet
            if time.monotonic() - t > timeout:
                raise TimeoutError(f"BUSY bleibt high ({what}) – Verkabelung von BUSY/RST prüfen, "
                                   "Schalter Display Config am HAT probieren (B, sonst A)")
            time.sleep(0.01)
        return time.monotonic() - t

    def init(self):
        self.p.set("pwr", True); time.sleep(0.05)
        for v, s in ((True, .02), (False, .002), (True, .02)):   # Reset
            self.p.set("rst", v); time.sleep(s)
        self.cmd(0x12); self.wait("Reset")                          # Software-Reset
        self.cmd(0x46, 0xF7); self.wait("RAM schwarz")
        self.cmd(0x47, 0xF7); self.wait("RAM rot")
        self.cmd(0x0C, 0xAE, 0xC7, 0xC3, 0xC0, 0x40)                 # Soft start
        self.cmd(0x01, 0xAF, 0x02, 0x01)                             # 528 Zeilen
        self.cmd(0x11, 0x01)                                         # Datenrichtung
        self.cmd(0x44, 0x00, 0x00, 0x6F, 0x03)                       # x 0 … 879
        self.cmd(0x45, 0xAF, 0x02, 0x00, 0x00)                       # y 527 … 0
        self.cmd(0x3C, 0x01)                                         # Rand
        self.cmd(0x18, 0x80)                                         # interner Temperatursensor
        self.cmd(0x22, 0xB1); self.cmd(0x20); self.wait("Temperatur laden")
        self.cmd(0x4E, 0x00, 0x00); self.cmd(0x4F, 0xAF, 0x02)

    def show(self, black: bytes, update: int = 0xC7, red_bypass: bool = False):
        if red_bypass:
            self.cmd(0x21, 0x40, 0x00)                               # Rot-RAM ignorieren (als 0 lesen)
        self.cmd(0x4F, 0xAF, 0x02)
        self.cmd(0x24); self.data_bulk(black)                        # Schwarz/Weiß: 1 = weiß
        self.cmd(0x4F, 0xAF, 0x02)
        self.cmd(0x26); self.data_bulk(bytes(len(black)))            # Rot: nichts
        self.cmd(0x22, update); self.cmd(0x20)
        return self.wait("Bild zeichnen", 60)

    def fast_mode(self, temp: int = 0x6E):
        """Schnelle Wellenform: dem Controller eine hohe Temperatur vorgeben, damit er die kurze
        Tabelle aus seinem Speicher lädt (wie Waveshares init_fast). Gilt bis zum nächsten init()."""
        self.cmd(0x1A, temp, 0x00)
        self.cmd(0x22, 0x91); self.cmd(0x20)
        return self.wait("schnelle Wellenform laden")

    def sleep(self):
        self.cmd(0x10, 0x01); time.sleep(0.1)
        self.p.set("pwr", False)

    def close(self):
        self.spi.close()


def test_image():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    def font(size):
        for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf"):
            try:
                return ImageFont.truetype(f, size)
            except OSError:
                pass
        return ImageFont.load_default()
    d.rectangle((0, 0, W - 1, H - 1), outline=0, width=6)
    d.text((40, 40), "Inklang auf dem A7Z", font=font(64), fill=0)
    d.text((40, 130), f"880 × 528 · {datetime.now():%d.%m.%Y %H:%M}", font=font(32), fill=0)
    for i in range(16):                                           # Graustufen-Ersatz: Streifen
        x = 40 + i * 50
        d.rectangle((x, 220, x + 40, 380), fill=0 if i % 2 == 0 else 1, outline=0)
    d.text((40, 420), "Oben links ist oben links? Dann stimmt die Ausrichtung.", font=font(26), fill=0)
    d.polygon([(W - 40, H - 40), (W - 140, H - 40), (W - 40, H - 140)], fill=0)
    return img.tobytes()


def pinmux(names):
    """Aus debugfs: welche Pins Linux unter diesen Namen kennt und wer sie gerade benutzt (braucht sudo)."""
    import glob
    out = []
    for f in glob.glob("/sys/kernel/debug/pinctrl/*/pinmux-pins"):
        try:
            for line in open(f):
                for n in names:
                    if f"({n})" in line or f" {n} " in line or line.rstrip().endswith(f"({n})"):
                        out.append(f"  {f.split('/')[-2]}: {line.strip()}")
        except OSError:
            pass
    return out


def probe(a):
    names = dict(rst=a.rst, dc=a.dc, busy=a.busy, pwr=a.pwr)
    pins = Pins(names)
    print("Pins:"); pins.show()
    spi_pins = ["PD10", "PD11", "PD12", "PD13"]
    rows = pinmux(list(names.values()) + spi_pins)
    print("\nIm Kernel (pinmux, unsere Pins sollten 'inklang-epd' bzw. SPI zeigen):")
    print("\n".join(rows) if rows else "  nichts gefunden – mit sudo starten")

    def sample(label, secs):
        t0, seen, last = time.monotonic(), [], None
        while time.monotonic() - t0 < secs:
            v = pins.get("busy")
            if v != last:
                seen.append(f"{time.monotonic() - t0:5.3f}s {'high' if v else 'low'}"); last = v
            time.sleep(0.002)
        print(f"  {label:34} BUSY: " + " -> ".join(seen))

    epd = EPD(pins, a.spi, a.hz)
    try:
        print("\nBUSY-Verlauf:")
        sample("PWR aus", 0.2)
        pins.set("pwr", True); sample("PWR an", 0.3)
        pins.set("rst", True); time.sleep(0.02); pins.set("rst", False); sample("RST low (Reset gehalten)", 0.1)
        pins.set("rst", True); sample("RST high (nach Reset)", 0.3)
        epd.cmd(0x12); sample("SSD1677: 0x12 Software-Reset", 0.5)
        epd.cmd(0x22, 0xB1); epd.cmd(0x20); sample("SSD1677: Temperatur laden", 1.0)
        pins.set("rst", False); time.sleep(0.01); pins.set("rst", True); time.sleep(0.02)
        epd.cmd(0x01, 0x07, 0x07, 0x3F, 0x3F); epd.cmd(0x04); sample("UC8179: 0x04 Power on", 1.0)
        epd.cmd(0x71); sample("UC8179: 0x71 Status", 0.2)
        epd.cmd(0x02); sample("UC8179: 0x02 Power off", 0.5)
        print("\nSo liest man das: SSD1677 geht nach 0x12 kurz auf high, UC8179 geht bei 0x04 kurz auf low."
              "\nÄndert sich BUSY nie, kommen die Befehle nicht an (Kabel, CS/DIN/CLK, Schalter, Flachbandkabel).")
    finally:
        try:
            pins.set("pwr", False)
        except Exception:
            pass
        epd.close(); pins.close()


def loopback(a):
    bus, cs = (int(x) for x in a.spi.rsplit("spidev", 1)[1].split("."))
    spi = spidev.SpiDev(); spi.open(bus, cs); spi.max_speed_hz = 1_000_000; spi.mode = 0
    sent = [0x55, 0xAA, 0x12, 0x34, 0xF0, 0x0F]
    got = spi.xfer2(list(sent)); spi.close()
    print("gesendet:", " ".join(f"{b:02X}" for b in sent))
    print("zurück:  ", " ".join(f"{b:02X}" for b in got))
    if got == sent:
        print("OK: SPI sendet auf Pin 19 und taktet auf Pin 23 – die SPI-Seite des A7Z funktioniert.")
    elif all(b == 0 for b in got) or all(b == 0xFF for b in got):
        print("Nichts zurück: Brücke 19↔21 prüfen. Sitzt sie, ist SPI1 nicht auf diesen Pins aktiv (rsetup-Overlay).")
    else:
        print("Verfälscht zurück: Wackelkontakt an der Brücke oder zu lange Kabel.")


def bench(a):
    from PIL import Image, ImageDraw, ImageFont
    def frame(text, invert=False):
        img = Image.new("1", (W, H), 0 if invert else 1); d = ImageDraw.Draw(img)
        try:
            f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
        except OSError:
            f = ImageFont.load_default()
        d.text((40, 200), text, font=f, fill=1 if invert else 0)
        d.rectangle((0, 0, W - 1, H - 1), outline=1 if invert else 0, width=6)
        return img.tobytes()
    pins = Pins(dict(rst=a.rst, dc=a.dc, busy=a.busy, pwr=a.pwr))
    epd = EPD(pins, a.spi, a.hz)
    res = []
    try:
        for mode in ("normal", "schnell"):
            for i in (1, 2):
                epd.init()
                if mode == "schnell":
                    epd.fast_mode(a.fast_temp)
                t0 = time.monotonic()
                busy = epd.show(frame(f"{mode} {i}", invert=(i == 2)))
                total = time.monotonic() - t0
                res.append((mode, i, busy, total))
                print(f"  {mode:8} {i}: Panel arbeitet {busy:5.1f} s (mit Datenübertragung {total:5.1f} s)")
                time.sleep(2)
        epd.init(); epd.show(bytes([0xFF]) * (W * H // 8))          # zum Schluss weiß
        epd.sleep()
    finally:
        epd.close(); pins.close()
    print("\nDarauf achten: Ist das Bild im schnellen Modus genauso sauber schwarz/weiß, oder bleiben"
          "\nSchatten vom vorigen Bild bzw. ist Schwarz eher grau?")


MODES = [
    ("A", "normal (0xC7)", dict(update=0xC7)),
    ("B", "Modus 2 (0xCF)", dict(update=0xCF)),
    ("C", "normal, Rot-RAM aus", dict(update=0xC7, red_bypass=True)),
    ("D", "Modus 2, Rot-RAM aus", dict(update=0xCF, red_bypass=True)),
]


def modes(a):
    """Jeder Modus zeichnet zweimal (heller und dunkler Hintergrund), mit Buchstaben im Bild."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 200)
        small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 40)
    except OSError:
        big = small = ImageFont.load_default()
    def frame(letter, name, n):
        dark = n == 2
        img = Image.new("1", (W, H), 0 if dark else 1); d = ImageDraw.Draw(img); fg = 1 if dark else 0
        d.text((60, 80), letter, font=big, fill=fg)
        d.text((330, 150), name, font=small, fill=fg)
        d.text((330, 220), f"Bild {n} von 2", font=small, fill=fg)
        for i in range(8):
            d.rectangle((60 + i * 95, 400, 60 + i * 95 + 70, 470), fill=fg if i % 2 == 0 else 1 - fg)
        return img.tobytes()
    pins = Pins(dict(rst=a.rst, dc=a.dc, busy=a.busy, pwr=a.pwr))
    epd = EPD(pins, a.spi, a.hz)
    try:
        for letter, name, opts in MODES:
            if a.only and letter not in a.only.upper():
                continue
            for n in (1, 2):
                epd.init()
                try:
                    t = epd.show(frame(letter, name, n), **opts)
                    print(f"  {letter} {name:24} Bild {n}: {t:5.1f} s")
                except TimeoutError as e:
                    print(f"  {letter} {name:24} Bild {n}: Zeitüberschreitung ({e})")
                time.sleep(4)
        epd.init(); epd.show(bytes([0xFF]) * (W * H // 8))
        epd.sleep()
    finally:
        epd.close(); pins.close()
    print("\nPro Buchstabe notieren: wie lange sichtbar geflackert, ob invertiert wurde, ob das Bild sauber"
          "\nschwarz/weiß ist oder Schatten bzw. grau bleibt. Einzelne Modi: --modes --only BD")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pins", action="store_true", help="nur Pins prüfen")
    ap.add_argument("--clear", action="store_true", help="Display weiß machen")
    ap.add_argument("--probe", action="store_true", help="Fehlersuche (am besten mit sudo)")
    ap.add_argument("--loop", action="store_true", help="SPI-Rückschleife Pin 19 -> Pin 21 testen")
    ap.add_argument("--bench", action="store_true", help="Refresh-Dauer messen")
    ap.add_argument("--modes", action="store_true", help="Anzeigemodi vergleichen")
    ap.add_argument("--only", default="", help="mit --modes: nur diese Buchstaben, z. B. BD")
    ap.add_argument("--fast-temp", type=lambda x: int(x, 0), default=0x6E, help="Temperaturwert für den schnellen Modus")
    ap.add_argument("--spi", default="/dev/spidev1.0")
    ap.add_argument("--hz", type=int, default=4_000_000)
    ap.add_argument("--rst", default="PB1"); ap.add_argument("--dc", default="PL5")
    ap.add_argument("--busy", default="PJ25"); ap.add_argument("--pwr", default="PB5")
    a = ap.parse_args()
    if a.probe:
        return probe(a)
    if a.loop:
        return loopback(a)
    if a.bench:
        return bench(a)
    if a.modes:
        return modes(a)

    print("Pins:")
    pins = Pins(dict(rst=a.rst, dc=a.dc, busy=a.busy, pwr=a.pwr))
    pins.show()
    print(f"  BUSY liest gerade: {'high' if pins.get('busy') else 'low'}")
    if a.pins:
        pins.close(); return
    epd = EPD(pins, a.spi, a.hz)
    try:
        t = time.monotonic(); epd.init(); print(f"Init ok ({time.monotonic() - t:.1f} s)")
        buf = bytes([0xFF]) * (W * H // 8) if a.clear else test_image()
        print("Zeichne … (dauert bei diesem Panel etwa 15–25 s, es flackert dabei)")
        print(f"Fertig nach {epd.show(buf):.1f} s")
        epd.sleep()
    finally:
        epd.close(); pins.close()


if __name__ == "__main__":
    main()
