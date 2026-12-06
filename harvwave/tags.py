"""ID3 tagging and cover art.

Deliberately writes **ID3v2.3**, not the newer v2.4: a large share of car head
units and older in-dash players parse v2.3 correctly and show nothing at all for
v2.4. Cover art is re-encoded to a modest square JPEG for the same reason -
some units refuse artwork over a few hundred KB or non-square images.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from pathlib import Path

from mutagen.id3 import (
    APIC, COMM, ID3, ID3NoHeaderError, TALB, TCON, TDRC, TIT2, TPE1, TPE2,
    TPOS, TRCK, TXXX, TYER,
)
from mutagen.mp3 import MP3

log = logging.getLogger(__name__)

ART_MAX_PX = 600
ART_JPEG_QUALITY = 88


@dataclass
class TrackTags:
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    genre: str = ""
    year: str = ""
    track_no: int | None = None
    track_total: int | None = None
    disc_no: int | None = None
    source_url: str = ""
    comment: str = ""
    extra: dict[str, str] = field(default_factory=dict)


def prepare_cover(data: bytes, max_px: int = ART_MAX_PX) -> tuple[bytes, str] | None:
    """Centre-crop to a square and shrink. Returns (bytes, mime) or None.

    YouTube thumbnails are 16:9, so a straight embed shows a letterboxed strip
    where the album art should be; cropping to the middle square looks right on
    a head unit display.
    """
    if not data:
        return None
    try:
        from PIL import Image
    except ImportError:  # artwork is optional
        return (data, "image/jpeg")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        w, h = img.size
        if w != h:
            side = min(w, h)
            img = img.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
        if img.width > max_px:
            img = img.resize((max_px, max_px), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=ART_JPEG_QUALITY, optimize=True)
        return (buf.getvalue(), "image/jpeg")
    except Exception as exc:  # noqa: BLE001 - never fail a download over artwork
        log.warning("could not process cover art: %s", exc)
        return None


def write_mp3_tags(
    path: Path,
    tags: TrackTags,
    cover: bytes | None = None,
    *,
    replaygain_db: float | None = None,
) -> None:
    """Write ID3v2.3 tags (and optional artwork) onto an MP3 in place."""
    path = Path(path)
    try:
        id3 = ID3(path)
        id3.delete()
    except ID3NoHeaderError:
        id3 = ID3()

    if tags.title:
        id3.add(TIT2(encoding=3, text=tags.title))
    if tags.artist:
        id3.add(TPE1(encoding=3, text=tags.artist))
    if tags.album:
        id3.add(TALB(encoding=3, text=tags.album))
    if tags.album_artist:
        id3.add(TPE2(encoding=3, text=tags.album_artist))
    if tags.genre:
        id3.add(TCON(encoding=3, text=tags.genre))
    if tags.year:
        year = str(tags.year)[:4]
        id3.add(TDRC(encoding=3, text=year))
        # TYER is the v2.3 year frame; some units read only this one.
        id3.add(TYER(encoding=3, text=year))
    if tags.track_no:
        text = f"{tags.track_no}/{tags.track_total}" if tags.track_total else str(tags.track_no)
        id3.add(TRCK(encoding=3, text=text))
    if tags.disc_no:
        id3.add(TPOS(encoding=3, text=str(tags.disc_no)))
    if tags.comment:
        id3.add(COMM(encoding=3, lang="eng", desc="", text=tags.comment))
    if tags.source_url:
        id3.add(TXXX(encoding=3, desc="HARVWAVE_SOURCE", text=tags.source_url))
    for desc, value in tags.extra.items():
        id3.add(TXXX(encoding=3, desc=desc, text=value))

    if replaygain_db is not None:
        # Volume levelling without touching a single audio sample.
        id3.add(TXXX(encoding=3, desc="replaygain_track_gain", text=f"{replaygain_db:+.2f} dB"))
        id3.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=f"{replaygain_db:+.2f} dB"))

    if cover:
        prepared = prepare_cover(cover)
        if prepared:
            blob, mime = prepared
            id3.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=blob))

    # v2.3 with ISO-8859-1/UTF-16 frames is what old head units understand.
    id3.save(path, v2_version=3, v1=2)


def read_mp3_summary(path: Path) -> dict:
    """Small helper used by the UI and the tests to confirm what was written."""
    audio = MP3(Path(path))
    id3 = audio.tags
    def first(key):
        frame = id3.get(key) if id3 else None
        return str(frame.text[0]) if frame and getattr(frame, "text", None) else ""
    return {
        "title": first("TIT2"),
        "artist": first("TPE1"),
        "album": first("TALB"),
        "track": first("TRCK"),
        "year": first("TDRC") or first("TYER"),
        "genre": first("TCON"),
        "has_cover": bool(id3 and id3.getall("APIC")) if id3 else False,
        "id3_version": ".".join(str(n) for n in id3.version) if id3 else "",
        "length": audio.info.length,
        "bitrate": audio.info.bitrate,
        "sample_rate": audio.info.sample_rate,
        "channels": getattr(audio.info, "channels", None),
        "bitrate_mode": str(getattr(audio.info, "bitrate_mode", "")),
    }
