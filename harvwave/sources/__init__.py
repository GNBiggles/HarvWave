"""Search providers.

Audio always comes from a source that serves plain, unencrypted streams
(YouTube, SoundCloud, Bandcamp, archive.org, ... anything yt-dlp handles).
Apple Music is used as a *catalogue*: its public Search API gives accurate
titles, albums, track numbers and square artwork, and HarvWave then finds the
same recording on a source it can actually read. HarvWave never touches
DRM-protected streams.
"""
from __future__ import annotations

from .base import Track, SearchError
from . import apple, ytdlp_search

PROVIDERS = {
    "youtube": {
        "label": "YouTube",
        "search": ytdlp_search.search_youtube,
        "note": "Widest catalogue. Audio is Opus or AAC.",
    },
    "soundcloud": {
        "label": "SoundCloud",
        "search": ytdlp_search.search_soundcloud,
        "note": "Good for remixes, sets and independent uploads. Original file when the uploader allows downloads.",
    },
    "applemusic": {
        "label": "Apple Music",
        "search": apple.search,
        "note": "Catalogue search for clean tags and square artwork; audio is fetched from a non-DRM source.",
    },
}

DEFAULT_PROVIDERS = ["youtube", "applemusic", "soundcloud"]

__all__ = ["Track", "SearchError", "PROVIDERS", "DEFAULT_PROVIDERS", "apple", "ytdlp_search"]
