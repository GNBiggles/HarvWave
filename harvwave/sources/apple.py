"""Apple Music catalogue search, via Apple's public iTunes Search API.

This reads *metadata only* - titles, artists, albums, track numbers, artwork.
Apple Music audio is DRM-protected and HarvWave does not touch it; after you
pick a catalogue hit, the audio is located on a source that serves open streams
(the same thing you would get by searching YouTube yourself, but with Apple's
tags and square cover art attached).
"""
from __future__ import annotations

import logging
import re
import time

import requests

from .base import SearchError, Track, make_id

log = logging.getLogger(__name__)

SEARCH_ENDPOINT = "https://itunes.apple.com/search"
LOOKUP_ENDPOINT = "https://itunes.apple.com/lookup"
# Generic client string: no user or machine details are ever sent.
USER_AGENT = "HarvWave/0.1 (+https://github.com/GNBiggles/HarvWave)"
TIMEOUT = 20
_MIN_INTERVAL = 0.35  # Apple rate-limits this endpoint at roughly 20 calls/minute.
_last_call = 0.0


def _get(url: str, params: dict) -> dict:
    global _last_call
    wait = _MIN_INTERVAL - (time.monotonic() - _last_call)
    if wait > 0:
        time.sleep(wait)
    try:
        resp = requests.get(url, params=params, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        _last_call = time.monotonic()
        resp.raise_for_status()
        return resp.json() or {}
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 403:
            raise SearchError("Apple's catalogue API refused the request (rate limited). Try again shortly.") from exc
        raise SearchError(f"Apple Music search failed: {exc}") from exc
    except (requests.RequestException, ValueError) as exc:
        raise SearchError(f"Apple Music search failed: {exc}") from exc


def _artwork(url: str, size: int = 600) -> str:
    """Apple serves any square size; the API hands back the 100px thumbnail."""
    if not url:
        return ""
    return re.sub(r"/\d+x\d+(bb)?\.jpg", f"/{size}x{size}bb.jpg", url)


def _to_track(item: dict) -> Track:
    millis = item.get("trackTimeMillis")
    duration = (millis / 1000.0) if isinstance(millis, (int, float)) else None
    release = str(item.get("releaseDate") or "")
    return Track(
        id=make_id("applemusic", str(item.get("trackId") or item.get("collectionId") or "")),
        provider="applemusic",
        title=(item.get("trackName") or item.get("collectionName") or "Untitled").strip(),
        artist=(item.get("artistName") or "").strip(),
        album=(item.get("collectionName") or "").strip(),
        album_artist=(item.get("collectionArtistName") or item.get("artistName") or "").strip(),
        duration=duration,
        url="",  # audio is not available from Apple; resolved later
        thumbnail=_artwork(item.get("artworkUrl100") or "", 300),
        artwork_url=_artwork(item.get("artworkUrl100") or "", 600),
        year=release[:4],
        genre=(item.get("primaryGenreName") or "").strip(),
        track_no=item.get("trackNumber"),
        track_total=item.get("trackCount"),
        disc_no=item.get("discNumber"),
        explicit=(item.get("trackExplicitness") == "explicit"),
        needs_resolve=True,
        extra={"apple_url": item.get("trackViewUrl") or "", "country": item.get("country")},
    )


def search(query: str, limit: int = 20, country: str = "us") -> list[Track]:
    data = _get(SEARCH_ENDPOINT, {
        "term": query, "media": "music", "entity": "song",
        "limit": max(1, min(limit, 50)), "country": country,
    })
    return [_to_track(item) for item in data.get("results", []) if item.get("wrapperType") == "track"]


def _to_album(item: dict) -> dict:
    """An album as the Albums tab shows it: not queueable until expanded."""
    release = str(item.get("releaseDate") or "")
    return {
        "kind": "album",
        "id": str(item.get("collectionId") or ""),
        "title": (item.get("collectionName") or "Untitled album").strip(),
        "artist": (item.get("artistName") or "").strip(),
        "thumbnail": _artwork(item.get("artworkUrl100") or "", 300),
        "artwork_url": _artwork(item.get("artworkUrl100") or "", 600),
        "year": release[:4],
        "genre": (item.get("primaryGenreName") or "").strip(),
        "track_count": item.get("trackCount"),
    }


def _to_artist(item: dict) -> dict:
    return {
        "kind": "artist",
        "id": str(item.get("artistId") or ""),
        "title": (item.get("artistName") or "Unknown artist").strip(),
        "artist": (item.get("artistName") or "").strip(),
        "thumbnail": "",
        "genre": (item.get("primaryGenreName") or "").strip(),
    }


def search_albums(query: str, limit: int = 20, country: str = "us") -> list[dict]:
    data = _get(SEARCH_ENDPOINT, {
        "term": query, "media": "music", "entity": "album",
        "limit": max(1, min(limit, 50)), "country": country,
    })
    return [_to_album(i) for i in data.get("results", []) if i.get("collectionId")]


def search_artists(query: str, limit: int = 20, country: str = "us") -> list[dict]:
    data = _get(SEARCH_ENDPOINT, {
        "term": query, "media": "music", "entity": "musicArtist",
        "limit": max(1, min(limit, 50)), "country": country,
    })
    return [_to_artist(i) for i in data.get("results", []) if i.get("artistId")]


def suggest(query: str, limit: int = 8, country: str = "us") -> dict:
    """Typeahead hints for the search box: one catalogue call, three kinds of hit.

    Apple's API takes a single entity per call, and a dropdown that waited for
    three round trips would trail behind the typing. So this asks for songs
    only - the richest rows, each already carrying collectionId and artistId -
    and reads the albums and artists back out of those same results.
    """
    data = _get(SEARCH_ENDPOINT, {
        "term": query, "media": "music", "entity": "song",
        "limit": max(1, min(limit * 4, 50)), "country": country,
    })
    items = [i for i in data.get("results", []) if i.get("wrapperType") == "track"]

    tracks: list[dict] = []
    albums: list[dict] = []
    artists: list[dict] = []
    seen_track: set[tuple[str, str]] = set()
    seen_album: set[str] = set()
    seen_artist: set[str] = set()

    for item in items:
        title = (item.get("trackName") or "").strip()
        artist = (item.get("artistName") or "").strip()
        key = (title.casefold(), artist.casefold())
        if title and key not in seen_track:
            seen_track.add(key)
            tracks.append({
                "kind": "track",
                "title": title,
                "artist": artist,
                "album": (item.get("collectionName") or "").strip(),
                "year": str(item.get("releaseDate") or "")[:4],
                "thumbnail": _artwork(item.get("artworkUrl100") or "", 100),
                # What the box should hold once this row is picked: the full
                # name, so the sources get an unambiguous phrase to match.
                "query": f"{artist} - {title}" if artist else title,
            })

        album_id = str(item.get("collectionId") or "")
        album_name = (item.get("collectionName") or "").strip()
        if album_id and album_name and album_id not in seen_album:
            seen_album.add(album_id)
            albums.append({
                "kind": "album",
                "id": album_id,
                "title": album_name,
                "artist": (item.get("collectionArtistName") or artist),
                "year": str(item.get("releaseDate") or "")[:4],
                "thumbnail": _artwork(item.get("artworkUrl100") or "", 100),
                "track_count": item.get("trackCount"),
            })

        artist_id = str(item.get("artistId") or "")
        if artist_id and artist and artist_id not in seen_artist:
            seen_artist.add(artist_id)
            artists.append({
                "kind": "artist",
                "id": artist_id,
                "title": artist,
                "artist": artist,
                "thumbnail": "",
                "genre": (item.get("primaryGenreName") or "").strip(),
            })

    # Songs are what people are usually reaching for, so they get the room; an
    # album or two and one artist are enough to offer the wider thing.
    return {"tracks": tracks[:limit], "albums": albums[:3], "artists": artists[:2]}


def album_tracks(collection_id: str, country: str = "us") -> list[Track]:
    """Every song on an album, in running order."""
    data = _get(LOOKUP_ENDPOINT, {"id": collection_id, "entity": "song", "country": country})
    tracks = [_to_track(i) for i in data.get("results", []) if i.get("wrapperType") == "track"]
    tracks.sort(key=lambda t: ((t.disc_no or 1), (t.track_no or 0)))
    return tracks


def artist_tracks(artist_id: str, limit: int = 50, country: str = "us") -> list[Track]:
    """An artist's songs, most prominent first."""
    data = _get(LOOKUP_ENDPOINT, {
        "id": artist_id, "entity": "song", "limit": max(1, min(limit, 200)), "country": country,
    })
    return [_to_track(i) for i in data.get("results", []) if i.get("wrapperType") == "track"]


APPLE_URL_RE = re.compile(
    r"music\.apple\.com/(?P<country>[a-z]{2})?/?(?P<kind>album|song|artist|playlist)/[^/]*/?(?P<id>(pl\.)?[A-Za-z0-9.\-]+)",
    re.I,
)


def expand_apple_url(url: str) -> list[Track]:
    """Turn an Apple Music album or song link into catalogue tracks."""
    m = APPLE_URL_RE.search(url)
    if not m:
        raise SearchError("That does not look like an Apple Music album, song or artist link.")
    kind = m.group("kind").lower()
    ident = m.group("id")
    country = (m.group("country") or "us").lower()

    if kind == "playlist" or ident.startswith("pl."):
        raise SearchError(
            "Apple Music playlist links are not available through Apple's public catalogue API. "
            "Open the playlist and paste an album or song link, or search for the tracks by name."
        )

    # A song link carries the track id in ?i=
    song_id = None
    qm = re.search(r"[?&]i=(\d+)", url)
    if qm:
        song_id = qm.group(1)

    if song_id or kind == "song":
        target = song_id or ident
        data = _get(LOOKUP_ENDPOINT, {"id": target, "entity": "song", "country": country})
        return [_to_track(i) for i in data.get("results", []) if i.get("wrapperType") == "track"]

    entity = "song" if kind == "album" else "song"
    params = {"id": ident, "entity": entity, "country": country}
    if kind == "artist":
        params["limit"] = 50
    data = _get(LOOKUP_ENDPOINT, params)
    tracks = [_to_track(i) for i in data.get("results", []) if i.get("wrapperType") == "track"]
    if not tracks:
        raise SearchError("Apple's catalogue returned no tracks for that link.")
    tracks.sort(key=lambda t: ((t.disc_no or 1), (t.track_no or 0)))
    return tracks
