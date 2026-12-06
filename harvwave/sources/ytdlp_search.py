"""Search and URL expansion via yt-dlp."""
from __future__ import annotations

import logging

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .base import SearchError, Track, make_id

log = logging.getLogger(__name__)

_FLAT_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
    "extract_flat": "in_playlist",
    "noplaylist": False,
    "ignoreerrors": True,
    "socket_timeout": 20,
}


def _ydl(extra: dict | None = None) -> YoutubeDL:
    opts = dict(_FLAT_OPTS)
    if extra:
        opts.update(extra)
    return YoutubeDL(opts)


def _entries(result: dict | None) -> list[dict]:
    if not result:
        return []
    entries = result.get("entries")
    if entries is None:
        return [result]
    return [e for e in entries if e]


def _thumb(entry: dict) -> str:
    if entry.get("thumbnail"):
        return entry["thumbnail"]
    thumbs = entry.get("thumbnails") or []
    if not thumbs:
        return ""
    with_area = [t for t in thumbs if t.get("url")]
    if not with_area:
        return ""
    # Pick a mid-size thumbnail: big ones are slow to paint in the results grid.
    with_area.sort(key=lambda t: (t.get("preference", 0), t.get("width") or 0))
    return with_area[len(with_area) // 2].get("url", "")


def _to_track(entry: dict, provider: str) -> Track:
    native = entry.get("id") or entry.get("url") or ""
    duration = entry.get("duration")
    try:
        duration = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration = None
    url = entry.get("webpage_url") or entry.get("url") or ""
    if provider == "youtube" and native and not url.startswith("http"):
        url = f"https://www.youtube.com/watch?v={native}"
    return Track(
        id=make_id(provider, native),
        provider=provider,
        title=(entry.get("title") or "Untitled").strip(),
        artist=(entry.get("artist") or entry.get("creator") or "").strip(),
        album=(entry.get("album") or "").strip(),
        duration=duration,
        url=url,
        thumbnail=_thumb(entry),
        uploader=(entry.get("uploader") or entry.get("channel") or entry.get("uploader_id") or "").strip(),
        extra={
            "view_count": entry.get("view_count"),
            "like_count": entry.get("like_count"),
            "live": bool(entry.get("is_live")),
            "availability": entry.get("availability"),
        },
    )


def _search(expr: str, provider: str) -> list[Track]:
    try:
        with _ydl() as ydl:
            info = ydl.extract_info(expr, download=False)
    except DownloadError as exc:
        raise SearchError(f"{provider} search failed: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise SearchError(f"{provider} search failed: {exc}") from exc
    tracks = [_to_track(e, provider) for e in _entries(info)]
    return [t for t in tracks if not t.extra.get("live")]


def search_youtube(query: str, limit: int = 20) -> list[Track]:
    return _search(f"ytsearch{max(1, min(limit, 50))}:{query}", "youtube")


def search_soundcloud(query: str, limit: int = 20) -> list[Track]:
    return _search(f"scsearch{max(1, min(limit, 50))}:{query}", "soundcloud")


def expand_url(url: str, limit: int = 200) -> list[Track]:
    """Turn a pasted link into one or many tracks.

    Works for any of the sites yt-dlp supports, including playlists, albums,
    channels and SoundCloud sets.
    """
    try:
        with _ydl({"playlistend": limit}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        raise SearchError(f"could not read {url}: {exc}") from exc
    provider = (info or {}).get("extractor_key", "").lower() or "url"
    provider = {"youtube": "youtube", "youtubetab": "youtube", "soundcloud": "soundcloud"}.get(provider, provider)
    tracks = []
    playlist_title = (info or {}).get("title") if (info or {}).get("entries") else ""
    for index, entry in enumerate(_entries(info), start=1):
        track = _to_track(entry, provider)
        if playlist_title:
            track.album = track.album or playlist_title
            track.track_no = track.track_no or index
        tracks.append(track)
    return tracks


def probe_formats(url: str) -> list[dict]:
    """List the audio formats a URL offers (used by the UI's quality readout)."""
    try:
        with YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as exc:  # noqa: BLE001
        raise SearchError(f"could not probe {url}: {exc}") from exc
    out = []
    for f in info.get("formats") or []:
        if f.get("acodec") in (None, "none"):
            continue
        out.append({
            "format_id": f.get("format_id"),
            "acodec": f.get("acodec"),
            "abr": f.get("abr"),
            "asr": f.get("asr"),
            "ext": f.get("ext"),
            "filesize": f.get("filesize") or f.get("filesize_approx"),
        })
    out.sort(key=lambda f: (f.get("abr") or 0), reverse=True)
    return out
