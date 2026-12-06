"""A tiny SQLite record of what has already been converted.

Used to skip re-downloading a track you already have on disk.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

from .config import APP_DIR

log = logging.getLogger(__name__)

DB_PATH = APP_DIR / "library.sqlite3"
_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS converted (
    key        TEXT PRIMARY KEY,
    path       TEXT NOT NULL,
    title      TEXT,
    artist     TEXT,
    profile    TEXT,
    source_url TEXT,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS converted_artist ON converted(artist);
"""


def _connect() -> sqlite3.Connection:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.executescript(_SCHEMA)
    return conn


def remember(key: str, path: Path, *, title: str = "", artist: str = "", profile: str = "", source_url: str = "") -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO converted(key, path, title, artist, profile, source_url, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (key, str(path), title, artist, profile, source_url, time.time()),
        )


def lookup(key: str) -> dict | None:
    """Return the record for `key`, but only if the file is still on disk."""
    with _lock, _connect() as conn:
        row = conn.execute(
            "SELECT key, path, title, artist, profile, source_url, created_at FROM converted WHERE key=?",
            (key,),
        ).fetchone()
    if not row:
        return None
    record = dict(zip(("key", "path", "title", "artist", "profile", "source_url", "created_at"), row))
    if not Path(record["path"]).exists():
        forget(key)
        return None
    return record


def forget(key: str) -> None:
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM converted WHERE key=?", (key,))


def recent(limit: int = 8) -> list[dict]:
    """Most recently converted tracks, newest first, skipping deleted files."""
    return _rows("ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 200)),))


def all_tracks(query: str = "", limit: int = 500) -> list[dict]:
    """Everything HarvWave has converted, optionally filtered by text."""
    if query:
        like = f"%{query.strip()}%"
        return _rows(
            "WHERE title LIKE ? OR artist LIKE ? ORDER BY created_at DESC LIMIT ?",
            (like, like, limit),
        )
    return _rows("ORDER BY created_at DESC LIMIT ?", (limit,))


def _rows(clause: str, params: tuple) -> list[dict]:
    columns = ("key", "path", "title", "artist", "profile", "source_url", "created_at")
    with _lock, _connect() as conn:
        rows = conn.execute(
            f"SELECT {', '.join(columns)} FROM converted {clause}", params
        ).fetchall()
    out = []
    for row in rows:
        record = dict(zip(columns, row))
        path = Path(record["path"])
        if not path.exists():
            continue
        record["name"] = path.name
        record["size_bytes"] = path.stat().st_size
        out.append(record)
    return out


def count() -> int:
    with _lock, _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM converted").fetchone()[0])


AUDIO_SUFFIXES = (".mp3",)


def known_paths() -> set[str]:
    with _lock, _connect() as conn:
        return {row[0] for row in conn.execute("SELECT path FROM converted")}


def rescan(folder: Path, limit: int = 5000) -> dict:
    """Put MP3s that are on disk but missing from the record back in the Library.

    The record is only a note of what has been converted, so a file that exists
    but is not in it plays perfectly well and is simply invisible in the
    Library. That happens after the record is deleted, or when files are copied
    into the folder from somewhere else. This walks the folder and registers the
    strays, taking the title and artist from each file's own tags.

    Anything already recorded is left exactly as it is, so a second run changes
    nothing.
    """
    # Local import: this is the only thing in here that needs a tag reader, and
    # the record itself should not drag mutagen in on every start.
    from .tags import read_mp3_summary

    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise FileNotFoundError(f"{folder} is not a folder.")

    # Compare resolved paths, case-folded, so a file recorded as C:\...\x.mp3
    # is not added a second time as c:\...\x.mp3.
    known: set[str] = set()
    for recorded in known_paths():
        try:
            known.add(str(Path(recorded).resolve()).casefold())
        except OSError:
            continue

    added = 0
    already = 0
    for path in sorted(folder.rglob("*")):
        if added >= limit:
            break
        if path.suffix.lower() not in AUDIO_SUFFIXES or not path.is_file():
            continue
        try:
            resolved = str(path.resolve())
        except OSError:
            continue
        if resolved.casefold() in known:
            already += 1
            continue

        title = ""
        artist = ""
        try:
            summary = read_mp3_summary(path)
            title = (summary.get("title") or "").strip()
            artist = (summary.get("artist") or "").strip()
        except Exception as exc:  # noqa: BLE001 - an unreadable tag is not fatal
            log.debug("no readable tags on %s: %s", path, exc)
        # A file with no title tag is still worth listing; its name is the
        # best name anyone has for it.
        if not title:
            title = path.stem

        # Keyed by the file, because a rescanned track has no source URL to key
        # it to. That also means a second rescan recognises it and moves on.
        remember(f"file:{resolved}", path, title=title, artist=artist, profile="rescan")
        known.add(resolved.casefold())
        added += 1

    return {"folder": str(folder), "added": added, "already_known": already}
