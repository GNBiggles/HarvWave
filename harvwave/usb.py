"""Copy finished tracks onto a USB stick in a layout car stereos cope with."""
from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .names import fat32_safe, sanitize

from . import processes

log = logging.getLogger(__name__)

LAYOUTS = {
    "flat": "One folder (safest)",
    "artist": "Artist folders",
    "artist-album": "Artist / Album",
}


@dataclass
class ExportResult:
    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    playlist: str = ""
    target: str = ""
    bytes_copied: int = 0
    warnings: list[str] = field(default_factory=list)


def list_removable_drives() -> list[dict]:
    """Best-effort list of mounted removable volumes. Never raises."""
    system = platform.system()
    try:
        if system == "Darwin":
            return _volumes_macos()
        if system == "Windows":
            return _volumes_windows()
        return _volumes_linux()
    except Exception as exc:  # noqa: BLE001 - the UI always offers manual entry
        log.info("could not enumerate drives: %s", exc)
        return []


def _free_space(path: Path) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


def _entry(path: Path, label: str = "") -> dict:
    return {
        "path": str(path),
        "label": label or path.name,
        "free_bytes": _free_space(path),
        "filesystem": _filesystem(path),
    }


def _filesystem(path: Path) -> str:
    system = platform.system()
    try:
        if system == "Linux":
            out = processes.run(["findmnt", "-n", "-o", "FSTYPE", "--target", str(path)],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
            return out
        if system == "Darwin":
            out = processes.run(["diskutil", "info", str(path)], capture_output=True, text=True, timeout=10).stdout
            for line in out.splitlines():
                if "File System Personality" in line:
                    return line.split(":", 1)[1].strip()
    except (subprocess.SubprocessError, OSError):
        pass
    return ""


def _volumes_linux() -> list[dict]:
    seen: list[dict] = []
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    roots = [Path("/media"), Path(f"/media/{user}"), Path(f"/run/media/{user}"), Path("/mnt")]
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if child.is_dir() and os.access(child, os.W_OK) and any(child.iterdir() or [True]):
                if str(child) not in {e["path"] for e in seen}:
                    seen.append(_entry(child))
    return seen


def _volumes_macos() -> list[dict]:
    out = []
    volumes = Path("/Volumes")
    if volumes.is_dir():
        for child in sorted(volumes.iterdir()):
            if child.is_dir() and not child.is_symlink() and os.access(child, os.W_OK):
                out.append(_entry(child))
    return out


def _volumes_windows() -> list[dict]:
    out: list[dict] = []
    try:
        proc = processes.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Volume | Where-Object {$_.DriveType -eq 'Removable' -and $_.DriveLetter} |"
             " ForEach-Object { \"$($_.DriveLetter)|$($_.FileSystemLabel)|$($_.FileSystem)|$($_.SizeRemaining)\" }"],
            capture_output=True, text=True, timeout=25,
        )
        for line in proc.stdout.splitlines():
            parts = line.strip().split("|")
            if len(parts) >= 4 and parts[0]:
                out.append({
                    "path": f"{parts[0]}:\\",
                    "label": parts[1] or f"{parts[0]}:",
                    "filesystem": parts[2],
                    "free_bytes": int(parts[3]) if parts[3].isdigit() else 0,
                })
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        log.info("powershell volume scan failed: %s", exc)
    return out


def export(
    files: list[Path],
    target: Path,
    *,
    layout: str = "flat",
    number_prefix: bool = True,
    write_playlist: bool = True,
    subfolder: str = "Music",
    ascii_only: bool = True,
    overwrite: bool = False,
) -> ExportResult:
    """Copy `files` onto `target`, named and ordered for a car stereo."""
    result = ExportResult(target=str(target))
    target = Path(target).expanduser()
    if not target.is_dir():
        raise FileNotFoundError(f"{target} is not a mounted folder")

    root = target / sanitize(subfolder, ascii_only=True) if subfolder else target
    root.mkdir(parents=True, exist_ok=True)

    # The same file can reach here twice: queue a song again after clearing
    # the list and it finishes as a second job with the same output path. With
    # track numbers on, the second copy lands beside the first under a new name
    # instead of overwriting it, so one song becomes two on the stick.
    existing: list[Path] = []
    missing: list[str] = []
    seen: set[Path] = set()
    for item in files:
        path = Path(item)
        key = path.resolve()
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            existing.append(path)
        else:
            missing.append(str(item))
    for m in missing:
        result.failed.append({"file": m, "error": "file no longer exists"})

    # Copying the library into the folder it already lives in is never what
    # "copy to USB" means, and it is an easy destination to pick by accident -
    # the output folder is the one the Browse button opens on. Left to run, the
    # track-number prefix puts a second copy of every song next to the first.
    here = root.resolve()
    if any(path.resolve().parent == here for path in existing):
        raise ValueError(
            "That is the folder your music is already in, so copying there would "
            "leave a second, numbered copy of every song beside the first. Choose "
            "your USB drive instead."
        )

    total = sum(Path(p).stat().st_size for p in existing)
    free = _free_space(root)
    if free and total > free:
        raise OSError(
            f"Not enough room: {total / 1048576:.0f} MB to copy, {free / 1048576:.0f} MB free on {target}."
        )

    fs = _filesystem(root).lower()
    if fs.startswith("fat") or "vfat" in fs or "msdos" in fs:
        for p in existing:
            if Path(p).stat().st_size > 4 * 1024**3 - 1:
                result.warnings.append(f"{Path(p).name} is over the 4 GB FAT32 file limit.")

    # Copy in sorted order: many head units play files in the order they were
    # written to the directory table rather than alphabetically.
    ordered = sorted(existing, key=lambda p: Path(p).name.lower())
    playlist_lines = ["#EXTM3U"]
    for index, src in enumerate(ordered, start=1):
        src = Path(src)
        folder = root
        if layout in ("artist", "artist-album"):
            artist, album = _artist_album(src)
            folder = folder / sanitize(artist or "Unknown Artist", ascii_only=ascii_only, max_len=40)
            if layout == "artist-album" and album:
                folder = folder / sanitize(album, ascii_only=ascii_only, max_len=40)
        folder.mkdir(parents=True, exist_ok=True)

        stem = sanitize(src.stem, ascii_only=ascii_only)
        name = f"{index:03d} - {stem}{src.suffix}" if number_prefix else f"{stem}{src.suffix}"
        dest = folder / name
        if dest.exists() and not overwrite:
            result.skipped.append(str(dest))
            playlist_lines.append(str(dest.relative_to(root)).replace(os.sep, "/"))
            continue
        try:
            shutil.copy2(src, dest)
            result.copied.append(str(dest))
            result.bytes_copied += dest.stat().st_size
            playlist_lines.append(str(dest.relative_to(root)).replace(os.sep, "/"))
        except OSError as exc:
            result.failed.append({"file": str(src), "error": str(exc)})

    for dest in result.copied:
        rel = str(Path(dest).relative_to(root))
        if not fat32_safe(rel):
            result.warnings.append(f"{rel} may not be readable on a FAT32 stick.")

    if write_playlist and len(playlist_lines) > 1:
        playlist = root / "HarvWave.m3u"
        try:
            playlist.write_text("\n".join(playlist_lines) + "\n", encoding="utf-8")
            result.playlist = str(playlist)
        except OSError as exc:
            result.warnings.append(f"Could not write playlist: {exc}")

    _flush(root)
    return result


def _artist_album(path: Path) -> tuple[str, str]:
    """Read artist/album back off the file so USB folders match the tags."""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path, easy=True)
        if audio:
            artist = (audio.get("albumartist") or audio.get("artist") or [""])[0]
            album = (audio.get("album") or [""])[0]
            return artist, album
    except Exception as exc:  # noqa: BLE001
        log.info("could not read tags from %s: %s", path, exc)
    # Fall back to the "Artist - Title" filename convention.
    stem = path.stem
    return (stem.split(" - ")[0] if " - " in stem else ""), ""


def _flush(path: Path) -> None:
    """Ask the OS to flush writes, so pulling the stick out is safe sooner."""
    try:
        if platform.system() == "Linux":
            processes.run(["sync", "-f", str(path)], timeout=120, check=False)
        elif platform.system() == "Darwin":
            processes.run(["sync"], timeout=120, check=False)
    except (subprocess.SubprocessError, OSError):
        pass
