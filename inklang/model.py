"""Datenmodell: was gerade auf Spotify läuft."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class QueueItem:
    title: str
    subtitle: str          # Interpret(en) bzw. Podcast-Name
    kind: str = "track"    # "track" | "episode"


@dataclass
class NowPlaying:
    kind: str              # "track" | "episode" | "ad"
    item_id: str
    title: str
    subtitle: str          # Interpret(en) bzw. Podcast-Name
    album: str             # Album bzw. leer bei Podcasts
    progress_ms: int
    duration_ms: int
    is_playing: bool
    device: str = ""
    cover_url: str | None = None
    queue: list[QueueItem] = field(default_factory=list)
    # Für die Webapp
    volume: int | None = None
    shuffle: bool = False
    repeat: str = "off"        # "off" | "context" (Playlist/Album) | "track" (Song)
    device_id: str = ""
    # Für Verlauf & Statistik
    uri: str = ""
    artists: list[tuple[str, str]] = field(default_factory=list)   # (spotify_id, name)
    context_uri: str = ""      # z. B. spotify:playlist:… (Discover Weekly erkennen)
    year: str = ""             # Erscheinungsjahr des Albums (großes Display)


@dataclass
class Device:
    id: str
    name: str
    type: str           # "Computer", "Smartphone", "Speaker", ...
    is_active: bool
    volume: int | None
