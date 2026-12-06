"""Turning files already on disk into conversion jobs.

Used by the Converter view: point HarvWave at a folder (or drop files on it)
and it converts them with the same quality rules as a download, keeping
whatever tags the files already carry.
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path

from .sources.base import Track

log = logging.getLogger(__name__)

AUDIO_SUFFIXES = {
    ".mp3", ".m4a", ".aac", ".flac", ".wav", ".aiff", ".aif", ".opus",
    ".ogg", ".oga", ".wma", ".alac", ".ape", ".wv", ".mka", ".m4b",
}


def read_existing_tags(path: Path) -> dict:
    """Keep the tags a file already has instead of throwing them away."""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path, easy=True)
        if not audio:
            return {}
        def first(key: str) -> str:
            value = audio.get(key)
            return str(value[0]) if value else ""
        track_no = first("tracknumber").split("/")[0]
        return {
            "title": first("title"),
            "artist": first("artist"),
            "album": first("album"),
            "album_artist": first("albumartist"),
            "genre": first("genre"),
            "year": first("date")[:4],
            "track_no": int(track_no) if track_no.isdigit() else None,
            "duration": getattr(getattr(audio, "info", None), "length", None),
        }
    except Exception as exc:  # noqa: BLE001 - tags are a bonus, not a requirement
        log.info("could not read tags from %s: %s", path, exc)
        return {}


def track_for_file(path: Path, *, delete_after: bool = False) -> Track:
    path = Path(path)
    tags = read_existing_tags(path)
    stem = path.stem
    title = tags.get("title") or stem
    artist = tags.get("artist") or ""
    if not artist and " - " in stem:
        # "Artist - Title.mp3" is the usual convention for untagged files.
        maybe_artist, maybe_title = stem.split(" - ", 1)
        artist, title = maybe_artist.strip(), (tags.get("title") or maybe_title.strip())
    return Track(
        id=f"file:{uuid.uuid4().hex[:10]}",
        provider="file",
        title=title,
        artist=artist,
        album=tags.get("album", ""),
        album_artist=tags.get("album_artist", ""),
        genre=tags.get("genre", ""),
        year=tags.get("year", ""),
        track_no=tags.get("track_no"),
        duration=tags.get("duration"),
        url="",
        extra={"local_path": str(path), "delete_source_after": delete_after},
    )


def scan_folder(folder: Path, *, recursive: bool = True, limit: int = 2000) -> list[Path]:
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise NotADirectoryError(f"{folder} is not a folder.")
    pattern = "**/*" if recursive else "*"
    found = [
        p for p in sorted(folder.glob(pattern))
        if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES
    ]
    return found[:limit]
