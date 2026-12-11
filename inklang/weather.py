"""Wetter für das große Display – von Open-Meteo (kostenlos, ohne Konto und Schlüssel).

Abgerufen wird höchstens einmal pro Stunde, und zwar im Hintergrund: ``Weather.get()`` gibt sofort
die letzten Werte zurück und stößt bei Bedarf einen Abruf an. Weil große Panels nur beim Songwechsel
neu zeichnen, erscheinen neue Werte mit dem nächsten Song. Fällt das Netz aus, bleiben die alten
Werte bis zu 6 Stunden stehen, danach verschwindet der Wetterblock.

Einstellungen (Webapp → System → Einstellungen → Wetter): ``weather.enabled``, ``weather.place``
(nur zur Anzeige), ``weather.lat`` / ``weather.lon``. Den Ort sucht ``geocode()`` per Name.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date

import requests

log = logging.getLogger("spotify-eink")

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
REFRESH = 3600          # s: so oft neu abrufen
RETRY = 600             # s: nach einem Fehler höchstens so lange warten (vorher 1, 2, 4, 8 Min)
MAX_AGE = 6 * 3600      # s: so lange alte Werte noch zeigen
DAYS_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# WMO-Wettercodes (https://open-meteo.com/en/docs) -> deutscher Kurztext
TEXT = {0: "Klar", 1: "Heiter", 2: "Leicht bewölkt", 3: "Bedeckt", 45: "Nebel", 48: "Raureifnebel",
        51: "Leichter Niesel", 53: "Niesel", 55: "Starker Niesel", 56: "Gefrierender Niesel", 57: "Gefrierender Niesel",
        61: "Leichter Regen", 63: "Regen", 65: "Starkregen", 66: "Gefrierender Regen", 67: "Gefrierender Regen",
        71: "Leichter Schnee", 73: "Schnee", 75: "Starker Schnee", 77: "Schneegriesel",
        80: "Regenschauer", 81: "Regenschauer", 82: "Starke Schauer", 85: "Schneeschauer", 86: "Schneeschauer",
        95: "Gewitter", 96: "Gewitter mit Hagel", 99: "Gewitter mit Hagel"}


def hm(s: str | None) -> str:
    """"07:42" -> "7:42" (wie man es spricht)."""
    return s[1:] if s and s.startswith("0") else (s or "")


def describe(code: int | None) -> str:
    return TEXT.get(int(code), "") if code is not None else ""


def parse(data: dict, today: date | None = None) -> dict:
    """Open-Meteo-Antwort -> {"now": {...}, "days": [{...}, ...]} (heute zuerst)."""
    cur = data.get("current") or {}
    dl = data.get("daily") or {}
    days = []
    for i, d in enumerate(dl.get("time") or []):
        dt = date.fromisoformat(d)
        if today and dt < today:
            continue
        def col(name):
            v = dl.get(name) or []
            return v[i] if i < len(v) else None
        days.append({"date": d, "day": DAYS_DE[dt.weekday()], "code": col("weather_code"),
                     "max": col("temperature_2m_max"), "min": col("temperature_2m_min"),
                     "rain": col("precipitation_probability_max"),
                     "sunrise": (col("sunrise") or "")[11:16], "sunset": (col("sunset") or "")[11:16]})
    now = {"temp": cur.get("temperature_2m"), "code": cur.get("weather_code"), "is_day": bool(cur.get("is_day", 1))}
    if now["temp"] is None or not days:
        raise ValueError("Wetterdaten unvollständig")
    return {"now": now, "days": days}


def fetch(lat: float, lon: float, timeout: float = 10) -> dict:
    r = requests.get(FORECAST_URL, timeout=timeout, params={
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "timezone": "auto", "forecast_days": 5,
        "current": "temperature_2m,weather_code,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                 "sunrise,sunset"})
    r.raise_for_status()
    return parse(r.json(), date.today())


def geocode(query: str, count: int = 8, timeout: float = 10) -> list[dict]:
    """Ortssuche: [{"name", "region", "country", "lat", "lon"}, ...]"""
    query = (query or "").strip()
    if len(query) < 2:
        return []
    r = requests.get(GEOCODE_URL, timeout=timeout,
                     params={"name": query, "count": count, "language": "de", "format": "json"})
    r.raise_for_status()
    out = []
    for g in r.json().get("results") or []:
        out.append({"name": g.get("name", ""), "region": g.get("admin1") or "", "district": g.get("admin2") or "",
                    "country": g.get("country") or "", "lat": round(float(g["latitude"]), 4),
                    "lon": round(float(g["longitude"]), 4)})
    return out


class Weather:
    def __init__(self, cfg: dict, fetcher=fetch, on_first=None):
        self.cfg = cfg
        self.on_first = on_first            # wird aufgerufen, wenn es erstmals (wieder) Werte gibt
        self._fetch = fetcher
        self._lock = threading.Lock()
        self._data: dict | None = None
        self._key: tuple | None = None      # (lat, lon) der gespeicherten Werte
        self._ok_at = 0.0                   # letzter erfolgreicher Abruf
        self._try_at = 0.0                  # letzter Versuch
        self._busy = False
        self._fails = 0                     # Fehlversuche in Folge (für kürzere Wartezeit gleich nach dem Start)
        self.error = ""

    def _where(self) -> tuple[float, float] | None:
        w = self.cfg.get("weather") or {}
        if not w.get("enabled") or w.get("lat") is None or w.get("lon") is None:
            return None
        return float(w["lat"]), float(w["lon"])

    def get(self, wait: bool = False) -> dict | None:
        """Aktuelle Werte (oder None). Stößt bei Bedarf einen Abruf im Hintergrund an."""
        where = self._where()
        if where is None:
            return None
        now = time.time()
        with self._lock:
            if self._key != where:                       # Ort geändert: alte Werte gelten nicht mehr
                self._data, self._ok_at, self._try_at, self._key = None, 0.0, 0.0, where
            due = (now - self._ok_at >= REFRESH) and (now - self._try_at >= self._retry_after())
            start = due and not self._busy
            if start:
                self._busy, self._try_at = True, now
        if start:
            t = threading.Thread(target=self._run, args=(where,), name="wetter", daemon=True)
            t.start()
            if wait:
                t.join(15)
        with self._lock:
            if self._data is None or self._key != where or now - self._ok_at > MAX_AGE:
                return None
            out = dict(self._data)
        out["place"] = (self.cfg.get("weather") or {}).get("place", "")
        out["time"] = self._ok_at
        return out

    def _retry_after(self) -> float:
        return 0 if not self._fails else min(RETRY, 60 * 2 ** (self._fails - 1))

    @staticmethod
    def _friendly(e: Exception) -> str:
        t = str(e)
        if "NameResolution" in t or "Name or service not known" in t or "Temporary failure in name resolution" in t:
            return "Open-Meteo gerade nicht erreichbar (Name nicht auflösbar – Netz oder DNS weg?)"
        if isinstance(e, requests.Timeout):
            return "Open-Meteo antwortet nicht (Zeitüberschreitung)"
        if isinstance(e, requests.ConnectionError):
            return "Keine Verbindung zu Open-Meteo"
        if isinstance(e, requests.HTTPError) and e.response is not None:
            return f"Open-Meteo meldet einen Fehler ({e.response.status_code})"
        return t[:200]

    def _run(self, where: tuple[float, float]) -> None:
        try:
            data = self._fetch(*where)
            with self._lock:
                first = self._data is None
                if self._key == where:
                    self._data, self._ok_at, self.error, self._fails = data, time.time(), "", 0
            log.info("Wetter aktualisiert: %s°, %s", data["now"]["temp"], describe(data["now"]["code"]))
            if first and self.on_first:
                self.on_first()                 # z. B. Display gleich neu zeichnen statt erst beim nächsten Song
        except Exception as e:  # Netz weg, Dienst gestört …
            self._fails += 1
            wait = round(self._retry_after() / 60)
            self.error = f"{self._friendly(e)}. Neuer Versuch in {wait} Min."
            log.warning("Wetter nicht abrufbar (Versuch %s): %s", self._fails, e)
        finally:
            with self._lock:
                self._busy = False


class DemoWeather(Weather):
    """Für --fake/--demo: feste Werte ohne Netz."""

    def __init__(self, cfg: dict, on_first=None):
        def _demo(lat, lon):
            today = date.today()
            codes = [(3, 1, 6, 40), (61, 3, 7, 80), (2, -1, 5, 10), (71, -3, 1, 60), (0, -4, 2, 0)]
            days = [{"date": (today.fromordinal(today.toordinal() + i)).isoformat(),
                     "day": DAYS_DE[(today.weekday() + i) % 7], "code": c, "min": lo, "max": hi, "rain": p,
                     "sunrise": f"07:{40 + i:02d}", "sunset": f"16:{3 + i:02d}"}
                    for i, (c, lo, hi, p) in enumerate(codes)]
            return {"now": {"temp": 4.2, "code": 3, "is_day": True}, "days": days}
        super().__init__(cfg, fetcher=_demo, on_first=on_first)

    def _where(self):
        return (48.21, 14.38)
