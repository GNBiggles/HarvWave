from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, asdict


class SearchError(RuntimeError):
    """A provider could not be reached or returned something unusable."""


@dataclass
class Track:
    """One searchable/queueable item, normalised across every provider."""

    id: str
    provider: str
    title: str
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    duration: float | None = None
    url: str = ""
    thumbnail: str = ""
    artwork_url: str = ""
    uploader: str = ""
    year: str = ""
    genre: str = ""
    track_no: int | None = None
    track_total: int | None = None
    disc_no: int | None = None
    explicit: bool = False
    # Catalogue-only hits (Apple Music) carry no playable URL until resolved.
    needs_resolve: bool = False
    resolved_from: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def display_artist(self) -> str:
        return self.artist or self.uploader or "Unknown Artist"

    def search_phrase(self) -> str:
        """What to type into an audio source to find this recording."""
        return " ".join(p for p in (self.artist, self.title) if p).strip() or self.title


def make_id(provider: str, native_id: str) -> str:
    native_id = (native_id or "").strip()
    if not native_id:
        native_id = hashlib.sha1(provider.encode()).hexdigest()[:10]
    return f"{provider}:{native_id}"
