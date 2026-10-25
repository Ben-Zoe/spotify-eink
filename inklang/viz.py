"""Live-Klangdaten für die Seite „Bühne“.

Spotify liefert neuen Apps keine Takt- oder Klangdaten mehr. Echte Bewegung zur Musik gibt es
darum nur, wenn sie über den Pi-Lautsprecher (Spotify Soloist) läuft: Dann liest Inklang mit, was
an die Soundkarte geht (PipeWire-Monitor, per parec), und berechnet etwa 25-mal pro Sekunde
  - 64 Frequenzbänder (40 Hz … 11 kHz, logarithmisch),
  - Pegel links/rechts (für die Röhren-Ansicht),
  - 128 Punkte der Wellenform (für die Linien-Ansicht).
Die Seite bekommt das per Server-Sent-Events. Gemessen wird nur, solange jemand zuschaut und
der Pi selbst spielt – sonst läuft nichts und kostet nichts.

Braucht numpy (install.sh installiert python3-numpy).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import select
import shutil
import subprocess
import threading
import time

log = logging.getLogger(__name__)

RATE = 22050
FPS = 25
HOP = RATE // FPS          # 882 Samples je Bild
WIN = 2048               # ~93 ms Fenster: genug Auflösung für den Bass
BANDS = 64
WAVE = 128
F_LO, F_HI = 40.0, 11000.0

try:
    import numpy as np
except ImportError:        # Pi ohne numpy: Bühne zeigt dann nur Muster
    np = None


def _env() -> dict:
    from .eq import _env as env
    return env()


def monitor_source() -> str | None:
    """Woher mitlesen: Equalizer-Ausgabe, sonst die Ausgabe von Soloist (USB-Soundkarte)."""
    from .eq import SINK, _sinks, _soloist_sink
    sinks = _sinks()
    if SINK in sinks:
        return SINK + ".monitor"
    s = _soloist_sink()
    if s and s in sinks:
        return s + ".monitor"
    return (sinks[0] + ".monitor") if sinks else None


class Analyzer:
    """Rechnet aus Rohdaten (int16, stereo) ein Bild für die Seite."""

    def __init__(self):
        self.window = np.hanning(WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(WIN, 1 / RATE)
        edges = np.geomspace(F_LO, F_HI, BANDS + 1)
        self.bins = [(max(1, int(np.searchsorted(freqs, a))), max(2, int(np.searchsorted(freqs, b)))) for a, b in
                     zip(edges[:-1], edges[1:])]
        self.bins = [(a, max(b, a + 1)) for a, b in self.bins]
        self.buf = np.zeros((WIN, 2), dtype=np.float32)
        self.gain = 1.0          # automatische Aussteuerung, damit leise und laute Songs ähnlich wirken
        self.level_gain = 1.0

    def frame(self, chunk: bytes) -> dict:
        s = np.frombuffer(chunk, dtype="<i2").astype(np.float32).reshape(-1, 2) / 32768.0
        n = min(len(s), WIN)
        self.buf = np.vstack([self.buf[n:], s[-n:]])
        mono = self.buf.mean(axis=1) * self.window
        spec = np.abs(np.fft.rfft(mono))
        bands = np.array([spec[a:b].mean() for a, b in self.bins], dtype=np.float32)
        bands *= np.linspace(1.0, 3.0, BANDS)         # Höhen sind von Natur aus leiser
        db = 20 * np.log10(bands + 1e-6)
        # Aussteuerung: Spitze langsam auf ~0 dB ziehen, Bereich 48 dB
        peak = float(db.max())
        target = 10 ** (-peak / 20) if peak > -60 else self.gain
        self.gain = self.gain * 0.97 + target * 0.03
        v = np.clip((db + 20 * np.log10(self.gain) + 48) / 48, 0, 1)
        rms = np.sqrt((s ** 2).mean(axis=0)) if len(s) else np.zeros(2)
        lvl_peak = float(rms.max())
        if lvl_peak > 1e-4:
            self.level_gain = self.level_gain * 0.98 + (0.7 / lvl_peak) * 0.02
        levels = np.clip(rms * self.level_gain, 0, 1)
        w = self.buf[-WIN:].mean(axis=1)
        idx = np.linspace(0, WIN - 1, WAVE).astype(int)
        wave = np.clip(w[idx] * self.level_gain * 1.4, -1, 1)
        enc = lambda a: base64.b64encode(a.astype(np.uint8).tobytes()).decode()   # noqa: E731
        return dict(l=1, b=enc(v * 255), v=[round(float(levels[0]), 3), round(float(levels[1]), 3)],
                    w=enc((wave + 1) * 127.5))


class Visualizer:
    def __init__(self, shared):
        self.shared = shared
        self.cv = threading.Condition()
        self.frame: dict = {"l": 0}
        self.seq = 0
        self.clients = 0
        self.thread: threading.Thread | None = None
        self.reason = ""

    # ---------------------------------------------------------- Zustand
    def _pi_playing(self) -> bool:
        solo = self.shared.soloist
        if not solo:
            return False
        try:
            pb = solo.now_playing()
        except Exception:
            return False
        return bool(pb and pb.is_playing)

    def available(self) -> tuple[bool, str]:
        if np is None:
            return False, "numpy fehlt – einmal ./update.sh ausführen"
        if not (shutil.which("parec")):
            return False, "parec fehlt – Pi-Lautsprecher mit ./setup_connect.sh einrichten"
        return True, ""

    @staticmethod
    def capture_cmd(src: str) -> list[str]:
        return ["parec", f"--device={src}", "--format=s16le", f"--rate={RATE}", "--channels=2",
                "--latency-msec=40", "--raw"]

    def _publish(self, frame: dict) -> None:
        with self.cv:
            self.frame = frame
            self.seq += 1
            self.cv.notify_all()

    # ---------------------------------------------------------- Messen
    def _run(self) -> None:
        proc = None
        analyzer = Analyzer() if np is not None else None
        try:
            while self.clients > 0:
                ok, why = self.available()
                if not ok or not self._pi_playing():
                    if proc:
                        proc.kill()
                        proc = None
                    self.reason = why
                    self._publish({"l": 0, "r": why})
                    time.sleep(1.0)
                    continue
                if proc is None:
                    src = monitor_source()
                    if not src:
                        self._publish({"l": 0, "r": "keine Tonausgabe gefunden"})
                        time.sleep(2)
                        continue
                    log.info("Bühne: lese Ton von %s", src)
                    proc = subprocess.Popen(self.capture_cmd(src), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                            env=_env(), bufsize=0)
                    pending = b""
                # nie blockierend lesen: liefert die Ausgabe gerade nichts (Pause), trotzdem weiter prüfen
                ready, _, _ = select.select([proc.stdout], [], [], 0.5)
                if not ready:
                    continue
                data = os.read(proc.stdout.fileno(), HOP * 4 * 4)
                if not data:
                    log.warning("Bühne: Tonaufnahme beendet, versuche es neu")
                    proc.kill()
                    proc = None
                    time.sleep(1)
                    continue
                pending += data
                if len(pending) < HOP * 4:
                    continue
                n = len(pending) // (HOP * 4) * (HOP * 4)
                chunk, pending = pending[n - HOP * 4:n], pending[n:]   # nur das neueste Stück zählt
                self._publish(analyzer.frame(chunk))
        except Exception:
            log.exception("Bühne: Messung abgebrochen")
        finally:
            if proc:
                proc.kill()
            with self.cv:
                self.thread = None
            log.info("Bühne: Messung beendet (niemand schaut zu)")

    # ---------------------------------------------------------- Abonnieren
    def stream(self):
        """Generator für /api/viz/stream (Server-Sent Events)."""
        with self.cv:
            self.clients += 1
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name="viz", daemon=True)
                self.thread.start()
            seq = -1
        try:
            yield "retry: 2000\n\n"
            last_send = 0.0
            while True:
                with self.cv:
                    self.cv.wait_for(lambda: self.seq != seq, timeout=2.0)
                    frame, seq = self.frame, self.seq
                now = time.time()
                if not frame.get("l") and now - last_send < 1.0:     # ohne Live-Ton reicht 1× pro Sekunde
                    continue
                last_send = now
                yield "data: " + json.dumps(frame, separators=(",", ":")) + "\n\n"
        finally:
            with self.cv:
                self.clients -= 1
