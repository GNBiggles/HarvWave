"""Download audio, convert it once, tag it, put it where the user asked."""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests
from yt_dlp import YoutubeDL

from . import processes
from . import library
from .config import Settings
from .matching import best_match
from .names import sanitize, track_filename, unique_path
from .quality import (
    PROFILES, EncodePlan, Profile, ffprobe_audio, format_selector, format_sort, plan_encode,
)
from .sources import ytdlp_search
from .sources.base import Track
from .tags import TrackTags, write_mp3_tags

log = logging.getLogger(__name__)

ProgressCb = Callable[[str, float, str], None]  # (stage, fraction 0-1, detail)

REPLAYGAIN_REFERENCE_LUFS = -18.0


class ConvertError(RuntimeError):
    pass


@dataclass
class ConvertResult:
    track: Track
    output_path: Path | None = None
    plan: EncodePlan | None = None
    source_description: str = ""
    skipped: bool = False
    skip_reason: str = ""
    size_bytes: int = 0
    resolved_url: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def quality_note(self) -> str:
        if self.plan:
            return self.plan.quality_note
        return ""


def _noop(stage: str, fraction: float, detail: str) -> None:
    return None


# --------------------------------------------------------------------------- #
# resolving catalogue hits to a readable audio source
# --------------------------------------------------------------------------- #

def resolve_audio_source(track: Track, *, limit: int = 8) -> Track:
    """Find an openly streamable upload of a catalogue-only track."""
    phrase = track.search_phrase()
    candidates: list[Track] = []
    errors: list[str] = []
    for search in (ytdlp_search.search_youtube, ytdlp_search.search_soundcloud):
        try:
            candidates.extend(search(phrase, limit=limit))
        except Exception as exc:  # noqa: BLE001 - try the next source
            errors.append(str(exc))
        if candidates:
            match, _score = best_match(track, candidates, query_text=phrase)
            if match:
                break
    match, score = best_match(track, candidates, query_text=phrase)
    if not match:
        detail = f" ({'; '.join(errors)})" if errors else ""
        raise ConvertError(
            f"Could not find an openly streamable copy of \"{phrase}\"{detail}. "
            "Paste a direct link for this one."
        )
    resolved = Track(**{**track.to_dict(), "url": match.url, "needs_resolve": False})
    resolved.resolved_from = f"{match.provider}:{match.title} ({match.uploader})"
    resolved.extra = {**track.extra, "match_score": round(score, 1), "match_url": match.url}
    if not resolved.duration:
        resolved.duration = match.duration
    if not resolved.thumbnail:
        resolved.thumbnail = match.thumbnail
    return resolved


# --------------------------------------------------------------------------- #
# download
# --------------------------------------------------------------------------- #

def _ydl_options(dest: Path, settings: Settings, progress_cb: ProgressCb) -> dict:
    def hook(status: dict) -> None:
        if status.get("status") == "downloading":
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            done = status.get("downloaded_bytes") or 0
            fraction = (done / total) if total else 0.0
            speed = status.get("speed") or 0
            detail = f"{done / 1048576:.1f} MB" + (f" at {speed / 1048576:.1f} MB/s" if speed else "")
            progress_cb("downloading", min(fraction, 0.999), detail)
        elif status.get("status") == "finished":
            progress_cb("downloading", 1.0, "download complete")

    opts: dict = {
        "format": format_selector(settings.profile),
        "format_sort": format_sort(),
        "outtmpl": str(dest / "%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "overwrites": True,
        "retries": 5,
        "fragment_retries": 10,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 4,
        "progress_hooks": [hook],
        "writethumbnail": bool(settings.embed_artwork),
        "postprocessors": [],  # HarvWave runs its own ffmpeg step
    }
    if settings.rate_limit_kbps:
        opts["ratelimit"] = settings.rate_limit_kbps * 1024
    if settings.cookies_from_browser:
        opts["cookiesfrombrowser"] = (settings.cookies_from_browser,)
    return opts


def download_audio(track: Track, dest: Path, settings: Settings, progress_cb: ProgressCb = _noop) -> tuple[Path, dict]:
    if not track.url:
        raise ConvertError("This track has no source URL yet.")
    progress_cb("downloading", 0.0, "contacting source")
    with YoutubeDL(_ydl_options(dest, settings, progress_cb)) as ydl:
        try:
            info = ydl.extract_info(track.url, download=True)
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            raise ConvertError(_friendly_download_error(exc)) from exc
    if info and info.get("entries"):
        info = next((e for e in info["entries"] if e), info)
    audio = _pick_downloaded_audio(dest)
    if not audio:
        raise ConvertError("The source returned no audio file.")
    return audio, info or {}


_AUDIO_SUFFIXES = {".m4a", ".mp3", ".opus", ".webm", ".ogg", ".oga", ".flac", ".wav", ".aac", ".mp4", ".mka", ".aiff", ".alac", ".wma"}
_ART_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def _pick_downloaded_audio(dest: Path) -> Path | None:
    files = [p for p in dest.iterdir() if p.is_file() and p.suffix.lower() in _AUDIO_SUFFIXES]
    if not files:
        return None
    return max(files, key=lambda p: p.stat().st_size)


def _downloaded_art(dest: Path) -> Path | None:
    files = [p for p in dest.iterdir() if p.is_file() and p.suffix.lower() in _ART_SUFFIXES]
    return max(files, key=lambda p: p.stat().st_size) if files else None


def _friendly_download_error(exc: Exception) -> str:
    text = str(exc)
    if "Sign in to confirm" in text or "bot" in text.lower() and "cookies" in text.lower():
        return (
            "The source asked HarvWave to prove it is not a bot. Set 'Use cookies from browser' "
            "in Settings to the browser you normally watch in, then retry."
        )
    if "Private video" in text or "members-only" in text.lower():
        return "That upload is private or members-only, so its audio cannot be read."
    if "Video unavailable" in text or "not available" in text.lower():
        return "That upload is unavailable (removed, or blocked in your country)."
    if "HTTP Error 429" in text or "Too Many Requests" in text:
        return "The source is rate-limiting you. Lower the concurrency in Settings and retry in a few minutes."
    if "DRM" in text or "protected" in text.lower():
        return "That stream is DRM-protected. HarvWave does not decrypt protected streams - pick another source."
    return re.sub(r"^ERROR:\s*", "", text).strip() or "Download failed."


# --------------------------------------------------------------------------- #
# ffmpeg
# --------------------------------------------------------------------------- #

_PROGRESS_TIME = re.compile(r"out_time_ms=(\d+)")


def run_ffmpeg(
    src: Path,
    out: Path,
    plan: EncodePlan,
    *,
    duration: float | None = None,
    progress_cb: ProgressCb = _noop,
    ffmpeg: str = "ffmpeg",
) -> None:
    """Run one ffmpeg pass, reporting progress parsed from its own output."""
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-i", str(src),
        "-map", "0:a:0", "-vn", "-map_metadata", "-1",
        *plan.ffmpeg_args,
        "-progress", "pipe:1", "-nostats",
        str(out),
    ]
    log.debug("ffmpeg: %s", " ".join(cmd))
    proc = processes.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        m = _PROGRESS_TIME.search(line)
        if m and duration:
            seconds = int(m.group(1)) / 1_000_000
            progress_cb("converting", min(seconds / duration, 0.999), f"{seconds:.0f}s / {duration:.0f}s")
    stderr = proc.stderr.read() if proc.stderr else ""
    code = proc.wait()
    if code != 0 or not out.exists() or out.stat().st_size == 0:
        raise ConvertError(f"ffmpeg failed: {stderr.strip() or f'exit code {code}'}")
    progress_cb("converting", 1.0, "conversion complete")


_LOUDNESS = re.compile(r"^\s*I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", re.M)


def measure_loudness(path: Path, ffmpeg: str = "ffmpeg") -> float | None:
    """Integrated loudness in LUFS, for ReplayGain tags. Never raises."""
    try:
        proc = processes.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
            capture_output=True, text=True, timeout=600,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("loudness scan failed: %s", exc)
        return None
    matches = _LOUDNESS.findall(proc.stderr or "")
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# artwork and tags
# --------------------------------------------------------------------------- #

def _fetch_artwork(track: Track, dest: Path) -> bytes | None:
    """Prefer the catalogue's square art, fall back to the upload's thumbnail."""
    for url in (track.artwork_url, track.thumbnail):
        if not url:
            continue
        try:
            resp = requests.get(url, timeout=20, headers={"User-Agent": "HarvWave/0.1"})
            resp.raise_for_status()
            if resp.content:
                return resp.content
        except requests.RequestException as exc:
            log.info("artwork fetch failed for %s: %s", url, exc)
    local = _downloaded_art(dest)
    if local:
        try:
            return local.read_bytes()
        except OSError:
            pass
    return None


def build_tags(track: Track, info: dict, settings: Settings) -> TrackTags:
    """Catalogue metadata wins; fall back to what the upload itself declared."""
    info = info or {}
    title = track.title or info.get("track") or info.get("title") or "Untitled"
    artist = (
        track.artist
        or info.get("artist")
        or info.get("creator")
        or info.get("uploader")
        or ""
    )
    # Strip a leading "Artist - " that YouTube titles usually carry.
    if artist and title.lower().startswith(f"{artist.lower()} - "):
        title = title[len(artist) + 3:].strip()
    return TrackTags(
        title=title.strip(),
        artist=artist.strip(),
        album=(track.album or info.get("album") or "").strip(),
        album_artist=(track.album_artist or track.artist or "").strip(),
        genre=(track.genre or info.get("genre") or "").strip(),
        year=(track.year or str(info.get("release_year") or "")[:4] or ""),
        track_no=track.track_no,
        track_total=track.track_total,
        disc_no=track.disc_no,
        source_url=track.extra.get("match_url") or track.url or "",
        comment="Converted with HarvWave",
    )


# --------------------------------------------------------------------------- #
# the whole pipeline for one track
# --------------------------------------------------------------------------- #

def convert_track(
    track: Track,
    settings: Settings,
    *,
    progress_cb: ProgressCb = _noop,
    cancelled: Callable[[], bool] = lambda: False,
) -> ConvertResult:
    profile: Profile = PROFILES.get(settings.profile, PROFILES["transparent"])
    result = ConvertResult(track=track)
    local_source = track.extra.get("local_path")

    cache_key = track.extra.get("local_path") or track.extra.get("match_url") or track.url or track.id
    if settings.skip_existing:
        existing = library.lookup(f"{cache_key}|{profile.key}")
        if existing:
            result.skipped = True
            result.skip_reason = "Already converted"
            result.output_path = Path(existing["path"])
            result.size_bytes = result.output_path.stat().st_size if result.output_path.exists() else 0
            progress_cb("done", 1.0, "already on disk")
            return result

    if not local_source and (track.needs_resolve or not track.url):
        progress_cb("resolving", 0.0, "locating an openly streamable copy")
        track = resolve_audio_source(track)
        result.track = track
        result.resolved_url = track.url
        cache_key = track.extra.get("match_url") or track.url

    output_dir = Path(settings.output_dir).expanduser()
    if settings.folder_per_artist:
        output_dir = output_dir / sanitize(track.display_artist, ascii_only=settings.ascii_filenames, max_len=48)
    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="harvwave-") as tmp:
        tmpdir = Path(tmp)
        if local_source:
            # A file the user handed us: read it where it is, never move or
            # delete their original.
            audio = Path(local_source)
            if not audio.is_file():
                raise ConvertError(f"{audio} is not there any more.")
            info = {"title": track.title}
            progress_cb("converting", 0.0, "reading file")
        else:
            audio, info = download_audio(track, tmpdir, settings, progress_cb)
        if cancelled():
            raise ConvertError("Cancelled")

        src = ffprobe_audio(audio)
        if src.duration is None:
            src.duration = track.duration
        plan = plan_encode(src, profile)
        result.plan = plan
        result.source_description = src.describe()
        progress_cb("converting", 0.0, plan.reason)

        tags = build_tags(track, info, settings)
        filename = track_filename(
            title=tags.title,
            artist=tags.artist,
            track_no=tags.track_no,
            suffix=plan.out_suffix,
            pattern=settings.naming_pattern,
            ascii_only=settings.ascii_filenames,
        )
        staged = tmpdir / f"out{plan.out_suffix}"

        if plan.action == "passthrough":
            shutil.copy2(audio, staged)
            progress_cb("converting", 1.0, "kept original file")
        else:
            run_ffmpeg(audio, staged, plan, duration=src.duration, progress_cb=progress_cb)

        if cancelled():
            raise ConvertError("Cancelled")

        gain = None
        if settings.write_gain_tags:
            progress_cb("analysing", 0.5, "measuring loudness for volume levelling")
            lufs = measure_loudness(staged)
            if lufs is not None:
                gain = REPLAYGAIN_REFERENCE_LUFS - lufs
            else:
                result.warnings.append("Could not measure loudness; no gain tag written.")

        if plan.out_suffix == ".mp3":
            cover = _fetch_artwork(track, tmpdir) if settings.embed_artwork else None
            if settings.embed_artwork and not cover:
                result.warnings.append("No cover art was available for this track.")
            try:
                write_mp3_tags(staged, tags, cover, replaygain_db=gain)
            except Exception as exc:  # noqa: BLE001 - a tagging failure must not lose the audio
                result.warnings.append(f"Could not write tags: {exc}")
        else:
            result.warnings.append(
                f"Kept as {plan.out_suffix.lstrip('.')}: tags and artwork are only written for MP3."
            )

        final = unique_path(output_dir, filename)
        shutil.move(str(staged), str(final))

    if track.extra.get("delete_source_after"):
        try:
            Path(local_source).unlink(missing_ok=True)
            parent = Path(local_source).parent
            if parent.name.startswith("upload-") and not any(parent.iterdir()):
                parent.rmdir()
        except OSError as exc:
            log.info("could not clean up upload %s: %s", local_source, exc)

    result.output_path = final
    result.size_bytes = final.stat().st_size
    library.remember(
        f"{cache_key}|{profile.key}",
        final,
        title=track.title,
        artist=track.display_artist,
        profile=profile.key,
        source_url=track.url,
    )
    progress_cb("done", 1.0, plan.quality_note)
    return result
