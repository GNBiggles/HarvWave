"""Filenames that car head units can actually read.

Factory stereos are the fussiest consumer of these files: most read a FAT32 USB
stick, many sort tracks by *filename* rather than by tag, a lot of them render
only a narrow ASCII-ish character set, and some truncate long names.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# Illegal on FAT32/NTFS, plus control characters.
_ILLEGAL = r'<>:"/\\|?*'
_ILLEGAL_RE = re.compile(f"[{re.escape(_ILLEGAL)}\x00-\x1f]")
_WS_RE = re.compile(r"\s+")
# Reserved DOS device names - Windows refuses a file called "CON.mp3".
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_TRANSLITERATE = {
    "&": "and", "–": "-", "—": "-", "‐": "-", "’": "'", "‘": "'",
    "“": '"', "”": '"', "…": "...", "·": "-", "×": "x", "ø": "o", "Ø": "O",
    "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ß": "ss", "đ": "d", "ł": "l",
}

MAX_STEM = 64


def ascii_fold(text: str) -> str:
    """Best-effort ASCII rendering, for head units with no Unicode font."""
    for src, dst in _TRANSLITERATE.items():
        text = text.replace(src, dst)
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.encode("ascii", "ignore").decode("ascii")


def sanitize(part: str, *, ascii_only: bool = False, max_len: int = MAX_STEM) -> str:
    """Turn one path component into something safe on FAT32, NTFS and ext4."""
    part = unicodedata.normalize("NFC", part or "")
    if ascii_only:
        folded = ascii_fold(part)
        # Folding a title written entirely in a non-Latin script leaves nothing
        # behind, and every such track would collide on "untitled". Keeping the
        # original characters is the lesser evil: the file stays identifiable
        # even if the head unit renders the name badly.
        part = folded if any(c.isalnum() for c in folded) else part
    part = _ILLEGAL_RE.sub("-", part)
    part = _WS_RE.sub(" ", part).strip()
    # FAT32 cannot store a name that ends in a dot or a space.
    part = part.rstrip(". ")
    if max_len and len(part) > max_len:
        part = part[:max_len].rstrip(". ")
    if part.upper() in _RESERVED or part.upper().split(".")[0] in _RESERVED:
        part = f"_{part}"
    # A title of nothing but punctuation (or non-Latin text that ASCII-folded
    # away entirely) would leave a meaningless name like "---".
    if not any(c.isalnum() for c in part):
        return "untitled"
    return part or "untitled"


def track_filename(
    *,
    title: str,
    artist: str | None = None,
    track_no: int | None = None,
    suffix: str = ".mp3",
    pattern: str = "{artist} - {title}",
    ascii_only: bool = False,
    number_width: int = 2,
) -> str:
    """Build a single filename from a naming pattern."""
    fields = {
        "title": (title or "Untitled").strip(),
        "artist": (artist or "Unknown Artist").strip(),
        "track": f"{track_no:0{number_width}d}" if track_no else "",
    }
    try:
        stem = pattern.format(**fields)
    except (KeyError, IndexError, ValueError):
        stem = f"{fields['artist']} - {fields['title']}"
    # Collapse the gaps left by an empty field (e.g. no track number).
    stem = re.sub(r"^[\s\-_.]+", "", stem)
    stem = re.sub(r"[\s\-_.]+$", "", stem)
    stem = re.sub(r"\s*-\s*-\s*", " - ", stem)
    return sanitize(stem, ascii_only=ascii_only) + suffix


def unique_path(directory: Path, filename: str) -> Path:
    """Add ' (2)', ' (3)' ... rather than overwriting an existing file."""
    directory = Path(directory)
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for n in range(2, 1000):
        candidate = directory / f"{sanitize(f'{stem} ({n})')}{suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"cannot find a free name for {filename} in {directory}")


def fat32_safe(path_str: str) -> bool:
    """Is every component of this relative path safe on a FAT32 stick?"""
    parts = [p for p in Path(path_str).parts if p not in ("/", "\\")]
    if not parts:
        return False
    for part in parts:
        if _ILLEGAL_RE.search(part) or part != part.rstrip(". ") or part.upper() in _RESERVED:
            return False
    # FAT32 path limit is 255 characters.
    return len("/".join(parts)) <= 255
