"""Playing a song through before deciding to keep it.

Thirty seconds is not enough to judge a recording by - the wrong version of a
song usually sounds right for the first verse - and the only full copy of it
is the upload the converter would fetch anyway. So this plays that: the track
is resolved to a direct audio URL and the bytes are passed on to the page as
they arrive. Nothing is written to disk, nothing joins the queue, and the
library is left alone.

The resolved URL stays here, under a token, rather than being handed to the
page. Two reasons: these URLs expire and are often tied to the address that
asked for them, so they are no use to anyone else; and an endpoint that
fetched whatever URL it was given would be a way to make this machine fetch
anything at all.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field

import requests
from yt_dlp import YoutubeDL

from .sources.base import Track

log = logging.getLogger(__name__)

# Long enough to listen to a song twice over, short enough that a resolved URL
# is unlikely to have expired underneath the player.
TOKEN_TTL = 1800.0
# A browser asks for a few ranges of one file at a time; this only has to hold
# what is actually being listened to.
MAX_TOKENS = 24
CHUNK = 64 * 1024
# Resolution reaches out to YouTube or SoundCloud, so it is not instant, but it
# must not hang the page either.
RESOLVE_TIMEOUT = 45


class StreamError(RuntimeError):
    """The track could not be turned into something a browser can play."""


@dataclass
class Playable:
    """A direct audio URL, with whatever is needed to fetch it."""

    url: str
    headers: dict = field(default_factory=dict)
    mime: str = "audio/mpeg"
    size: int = 0
    duration: float | None = None
    description: str = ""
    created_at: float = field(default_factory=time.monotonic)


_tokens: dict[str, Playable] = {}
_lock = threading.Lock()


def _remember(playable: Playable) -> str:
    token = uuid.uuid4().hex
    with _lock:
        _tokens[token] = playable
        now = time.monotonic()
        stale = [t for t, p in _tokens.items() if now - p.created_at > TOKEN_TTL]
        for t in stale:
            _tokens.pop(t, None)
        while len(_tokens) > MAX_TOKENS:
            oldest = min(_tokens, key=lambda t: _tokens[t].created_at)
            _tokens.pop(oldest, None)
    return token


def lookup(token: str) -> Playable | None:
    with _lock:
        playable = _tokens.get(token)
        if playable is None:
            return None
        if time.monotonic() - playable.created_at > TOKEN_TTL:
            _tokens.pop(token, None)
            return None
        return playable


def forget(token: str) -> None:
    with _lock:
        _tokens.pop(token, None)


# --------------------------------------------------------------------------- #
# picking something the browser can actually play
# --------------------------------------------------------------------------- #

# Codecs a WebView and every current browser play without help, best first.
# AAC in an MP4 container is the safest; Opus in WebM is fine in Chromium,
# which is what the desktop window is, but is worth less elsewhere.
_CODEC_RANK = (
    ("mp4a", 3),
    ("opus", 2),
    ("vorbis", 1),
    ("mp3", 3),
)

_MIME = {
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "webm": "audio/webm",
    "opus": "audio/ogg",
    "ogg": "audio/ogg",
    "mp3": "audio/mpeg",
    "mpga": "audio/mpeg",
}


def _codec_rank(acodec: str) -> int:
    acodec = (acodec or "").lower()
    for name, rank in _CODEC_RANK:
        if acodec.startswith(name):
            return rank
    return 0


def _usable(fmt: dict) -> bool:
    """Audio-only, fetchable with a plain GET, and nothing to decode by hand."""
    if not fmt.get("url"):
        return False
    if (fmt.get("acodec") or "none") == "none":
        return False
    # A video stream would mean downloading the picture to hear the sound.
    if (fmt.get("vcodec") or "none") != "none":
        return False
    protocol = (fmt.get("protocol") or "").lower()
    # Segmented streams are a manifest plus hundreds of parts: an <audio> tag
    # cannot play one, and assembling it here is the converter's job, not this.
    if protocol.startswith(("m3u8", "dash", "ism", "f4m")):
        return False
    return protocol in {"https", "http", ""}


def _pick_format(info: dict) -> dict:
    formats = [f for f in (info.get("formats") or []) if _usable(f)]
    if not formats:
        raise StreamError(
            "This one has no plain audio stream to play - only a segmented one. "
            "Convert it and it will appear in your library."
        )
    # Best playable codec first, then the better bitrate within that.
    return max(formats, key=lambda f: (_codec_rank(f.get("acodec")), f.get("abr") or 0))


def _mime_for(fmt: dict) -> str:
    ext = (fmt.get("ext") or "").lower()
    if ext in _MIME:
        return _MIME[ext]
    acodec = (fmt.get("acodec") or "").lower()
    if acodec.startswith("mp4a"):
        return "audio/mp4"
    if acodec.startswith("opus") or acodec.startswith("vorbis"):
        return "audio/webm"
    return "audio/mpeg"


def resolve(track: Track) -> tuple[str, Playable]:
    """Turn a track into a token the page can point an <audio> element at."""
    if not track.url:
        raise StreamError("There is no audio source on this one yet.")

    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": RESOLVE_TIMEOUT,
    }
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(track.url, download=False)
    except Exception as exc:  # noqa: BLE001 - every failure is the same to the page
        log.info("could not resolve %s for playback: %s", track.url, exc)
        raise StreamError("Could not open that for playing.") from exc

    if info and info.get("entries"):
        info = next((e for e in info["entries"] if e), info)
    if not info:
        raise StreamError("Could not open that for playing.")

    fmt = _pick_format(info)
    playable = Playable(
        url=fmt["url"],
        # yt-dlp says which headers the host expects; without them the CDN
        # usually answers 403.
        headers={k: v for k, v in (fmt.get("http_headers") or {}).items() if v},
        mime=_mime_for(fmt),
        size=int(fmt.get("filesize") or fmt.get("filesize_approx") or 0),
        duration=info.get("duration") or track.duration,
        description=f"{fmt.get('format_note') or fmt.get('format_id') or ''} "
                    f"{fmt.get('ext') or ''}".strip(),
    )
    return _remember(playable), playable


# --------------------------------------------------------------------------- #
# handing the bytes on
# --------------------------------------------------------------------------- #

def open_upstream(playable: Playable, range_header: str = "") -> requests.Response:
    """Start fetching, passing the player's own Range request straight through.

    Forwarding the range is what lets the player seek and show a timeline
    rather than treating the song as an endless stream.
    """
    headers = dict(playable.headers)
    if range_header:
        headers["Range"] = range_header
    try:
        response = requests.get(playable.url, headers=headers, stream=True, timeout=30)
    except requests.RequestException as exc:
        raise StreamError("The audio source stopped responding.") from exc
    if response.status_code >= 400:
        response.close()
        raise StreamError(f"The audio source refused the request ({response.status_code}).")
    return response


def body(response: requests.Response):
    """Yield the response as it arrives, and always close it afterwards."""
    try:
        for chunk in response.iter_content(chunk_size=CHUNK):
            if chunk:
                yield chunk
    finally:
        response.close()
