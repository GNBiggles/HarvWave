"""Audio quality planning.

The single rule HarvWave follows: never throw away audio you did not have to.

MP3 is a lossy codec, so the only way to get a *bit-identical* result is to not
re-encode at all.  Everything here exists to (a) copy the source stream through
untouched when it is already an acceptable MP3, and (b) when a re-encode is
unavoidable, encode well above the information content of the source so the
transcode is perceptually transparent.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import processes

# libmp3lame accepts 8000-48000 Hz only.
LAME_MAX_RATE = 48000
LOSSLESS_CODECS = {"flac", "alac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "wav", "tta", "wavpack", "ape"}
# Codecs that are already lossy: re-encoding to MP3 is "generation 2" audio.
LOSSY_CODECS = {"opus", "vorbis", "aac", "mp3", "mp4a", "ac3", "eac3", "wmav2"}


@dataclass(frozen=True)
class Profile:
    """An output profile the user can pick in the UI."""

    key: str
    label: str
    description: str
    container: str
    # None == keep source untouched (no encoding at all)
    lame_quality: int | None = None
    cbr_kbps: int | None = None
    # When False (the quality-first profiles) an MP3 source is always copied
    # through, because re-encoding a lossy file can only ever remove audio.
    size_reducing: bool = False
    allow_passthrough: bool = True

    @property
    def is_mp3(self) -> bool:
        return self.container == "mp3"


PROFILES: dict[str, Profile] = {
    "transparent": Profile(
        key="transparent",
        label="MP3 - transparent (recommended)",
        description=(
            "LAME V0 variable bitrate, roughly 220-260 kbps. Encodes well above what any "
            "streaming source actually contains, so the conversion is not audibly different "
            "from the source. Existing MP3s are copied through untouched."
        ),
        container="mp3",
        lame_quality=0,
    ),
    "mp3_320": Profile(
        key="mp3_320",
        label="MP3 - 320 kbps constant",
        description=(
            "Fixed 320 kbps. Bigger files than V0 with no real quality gain, but a few older "
            "car head units handle constant bitrate more reliably when seeking."
        ),
        container="mp3",
        cbr_kbps=320,
    ),
    "mp3_v2": Profile(
        key="mp3_v2",
        label="MP3 - V2 (smaller files)",
        description=(
            "LAME V2, roughly 170-210 kbps. Use when USB space matters more than the last few "
            "percent. This is the only profile that will shrink an MP3 you already have."
        ),
        container="mp3",
        lame_quality=2,
        size_reducing=True,
    ),
    "original": Profile(
        key="original",
        label="Keep original file (no conversion)",
        description=(
            "Zero quality loss of any kind: the downloaded audio is kept exactly as it came "
            "(usually Opus or M4A, sometimes FLAC). Many car stereos cannot play these - check yours."
        ),
        container="source",
        lame_quality=None,
    ),
}

DEFAULT_PROFILE = "transparent"


@dataclass
class SourceAudio:
    """What ffprobe found in the downloaded file."""

    path: Path
    codec: str = "unknown"
    bitrate_kbps: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    duration: float | None = None
    container: str = ""

    @property
    def is_lossless(self) -> bool:
        return self.codec in LOSSLESS_CODECS

    @property
    def is_mp3(self) -> bool:
        return self.codec == "mp3"

    def describe(self) -> str:
        bits = [self.codec or "unknown"]
        if self.bitrate_kbps:
            bits.append(f"{self.bitrate_kbps:.0f} kbps")
        if self.sample_rate:
            bits.append(f"{self.sample_rate / 1000:g} kHz")
        if self.channels == 1:
            bits.append("mono")
        return " / ".join(bits)


@dataclass
class EncodePlan:
    action: str  # "passthrough" | "remux" | "encode"
    ffmpeg_args: list[str] = field(default_factory=list)
    out_suffix: str = ".mp3"
    reason: str = ""
    quality_note: str = ""
    lossless_result: bool = False


def ffprobe_audio(path: Path, ffprobe: str = "ffprobe") -> SourceAudio:
    """Inspect a downloaded file. Never raises: unknown fields stay None."""
    info = SourceAudio(path=Path(path))
    try:
        out = processes.run(
            [
                ffprobe, "-v", "error", "-show_entries",
                "stream=codec_name,bit_rate,sample_rate,channels:format=format_name,duration,bit_rate",
                "-select_streams", "a:0", "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        data = json.loads(out or "{}")
    except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
        return info

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    if streams:
        s = streams[0]
        info.codec = (s.get("codec_name") or "unknown").lower()
        info.sample_rate = _int(s.get("sample_rate"))
        info.channels = _int(s.get("channels"))
        br = _int(s.get("bit_rate")) or _int(fmt.get("bit_rate"))
        if br:
            info.bitrate_kbps = br / 1000.0
    info.container = (fmt.get("format_name") or "").lower()
    try:
        info.duration = float(fmt.get("duration")) if fmt.get("duration") else None
    except (TypeError, ValueError):
        info.duration = None
    return info


def target_sample_rate(source_rate: int | None) -> int | None:
    """Resample only when the encoder cannot accept the source rate.

    Any resampling is itself a quality compromise, so we do it only above 48 kHz
    (where libmp3lame simply refuses) and we pick the rate in the same family to
    keep the conversion a clean integer ratio.
    """
    if not source_rate or source_rate <= LAME_MAX_RATE:
        return None
    return 48000 if source_rate % 48000 == 0 else 44100


def plan_encode(src: SourceAudio, profile: Profile) -> EncodePlan:
    """Decide how to turn `src` into the requested profile."""
    if profile.container == "source":
        return EncodePlan(
            action="passthrough",
            out_suffix=src.path.suffix or ".audio",
            reason="Profile keeps the original file, so nothing is re-encoded.",
            quality_note=f"Untouched source ({src.describe()}).",
            lossless_result=True,
        )

    # Already an MP3 we are happy with -> remux into a clean file, copying the
    # audio bitstream verbatim. Bit-identical audio, fixed tags and Xing header.
    if profile.is_mp3 and profile.allow_passthrough and src.is_mp3 and _mp3_passthrough(src, profile):
        return EncodePlan(
            action="remux",
            ffmpeg_args=["-c:a", "copy"],
            out_suffix=".mp3",
            reason=(
                "Source is already MP3, so the audio bitstream is copied bit-for-bit. "
                "Re-encoding it could only remove audio, never add any."
            ),
            quality_note=f"Copied without re-encoding ({src.describe()}).",
            lossless_result=True,
        )

    args: list[str] = ["-c:a", "libmp3lame"]
    if profile.cbr_kbps:
        args += ["-b:a", f"{profile.cbr_kbps}k"]
        rate_label = f"{profile.cbr_kbps} kbps CBR"
    else:
        args += ["-q:a", str(profile.lame_quality if profile.lame_quality is not None else 0)]
        rate_label = f"LAME V{profile.lame_quality} VBR"

    new_rate = target_sample_rate(src.sample_rate)
    if new_rate:
        args += ["-ar", str(new_rate)]
    if src.channels and src.channels > 2:
        args += ["-ac", "2"]

    # Xing/LAME header so head units can seek VBR files correctly.
    args += ["-write_xing", "1"]

    if src.is_lossless:
        reason = f"Source is lossless ({src.codec}); encoded once at {rate_label}."
        note = f"One lossy generation from a lossless master ({src.describe()})."
    else:
        reason = (
            f"Source is already lossy ({src.describe()}) and the car needs MP3, so it is "
            f"re-encoded at {rate_label} - far above the source's own bitrate, which keeps the "
            "conversion perceptually transparent."
        )
        note = f"Re-encoded from {src.describe()} at {rate_label}."
    if new_rate:
        reason += f" Resampled {src.sample_rate} Hz -> {new_rate} Hz because MP3 cannot exceed 48 kHz."
    return EncodePlan(action="encode", ffmpeg_args=args, out_suffix=".mp3", reason=reason, quality_note=note)


def _mp3_passthrough(src: SourceAudio, profile: Profile) -> bool:
    """Should this MP3 source be copied through instead of re-encoded?

    Almost always yes. Re-encoding an MP3 into another MP3 is a second lossy
    generation: it discards audio no matter how high the target bitrate is, so a
    quality-first profile must never do it. The one exception is a profile whose
    whole purpose is smaller files, and even then only when the source is
    actually bigger than the target.
    """
    if not profile.size_reducing:
        return True
    if src.bitrate_kbps is None:
        return True
    target = profile.cbr_kbps or _vbr_floor(profile.lame_quality)
    return src.bitrate_kbps <= target * 1.1


def _vbr_floor(lame_quality: int | None) -> float:
    """Approximate average bitrate of a LAME -q:a setting (kbps)."""
    table = {0: 245.0, 1: 225.0, 2: 190.0, 3: 175.0, 4: 165.0, 5: 130.0, 6: 115.0, 7: 100.0}
    return table.get(lame_quality if lame_quality is not None else 0, 190.0)


def estimate_size_mb(duration_s: float | None, profile: Profile) -> float | None:
    if not duration_s:
        return None
    kbps = profile.cbr_kbps or _vbr_floor(profile.lame_quality)
    if profile.container == "source":
        kbps = 160.0
    return (duration_s * kbps * 1000 / 8) / (1024 * 1024)


def tool_available(name: str) -> bool:
    return shutil.which(name) is not None


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def format_selector(profile_key: str) -> str:
    """yt-dlp format expression: always the best audio-only stream available.

    `download` is SoundCloud's original uploaded file (only served when the
    uploader enabled downloads) and is typically the highest quality option.
    """
    return "download/bestaudio[acodec!=none]/bestaudio/best"


def format_sort() -> list[str]:
    """Prefer lossless, then the highest real bitrate, then the highest sample rate."""
    return ["hasaud", "acodec:flac", "acodec:alac", "abr", "asr", "quality"]


def human_duration(seconds: float | None) -> str:
    if not seconds or seconds < 0 or math.isnan(seconds):
        return "--:--"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
