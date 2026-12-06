"""A tiny SQLite record of what has already been converted.

Used to skip re-downloading a track you already have on disk.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from .config import APP_DIR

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
