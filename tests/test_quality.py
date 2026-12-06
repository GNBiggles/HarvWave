"""The rules that decide whether audio gets re-encoded."""
from pathlib import Path

import pytest

from harvwave.quality import (
    PROFILES, SourceAudio, estimate_size_mb, ffprobe_audio, format_selector,
    human_duration, plan_encode, target_sample_rate,
)


def src(codec, bitrate=None, rate=44100, channels=2, duration=200.0):
    return SourceAudio(path=Path(f"x.{codec}"), codec=codec, bitrate_kbps=bitrate,
                       sample_rate=rate, channels=channels, duration=duration)


@pytest.mark.parametrize("bitrate", [96, 128, 192, 256, 320])
def test_mp3_source_is_never_reencoded_by_quality_profiles(bitrate):
    """Re-encoding MP3 to MP3 only destroys audio, whatever the target bitrate."""
    for key in ("transparent", "mp3_320"):
        plan = plan_encode(src("mp3", bitrate), PROFILES[key])
        assert plan.action == "remux", f"{key} re-encoded a {bitrate}kbps MP3"
        assert plan.ffmpeg_args == ["-c:a", "copy"]
        assert plan.lossless_result is True


def test_size_reducing_profile_shrinks_a_big_mp3_but_leaves_a_small_one():
    assert plan_encode(src("mp3", 320), PROFILES["mp3_v2"]).action == "encode"
    assert plan_encode(src("mp3", 128), PROFILES["mp3_v2"]).action == "remux"


@pytest.mark.parametrize("codec,bitrate", [("opus", 160), ("aac", 128), ("vorbis", 130)])
def test_lossy_non_mp3_sources_are_encoded_well_above_source_bitrate(codec, bitrate):
    plan = plan_encode(src(codec, bitrate), PROFILES["transparent"])
    assert plan.action == "encode"
    assert plan.ffmpeg_args[:4] == ["-c:a", "libmp3lame", "-q:a", "0"]
    assert plan.lossless_result is False


def test_lossless_source_encodes_once_and_says_so():
    plan = plan_encode(src("flac"), PROFILES["transparent"])
    assert plan.action == "encode"
    assert "lossless" in plan.reason.lower()


def test_original_profile_never_touches_the_audio():
    for codec in ("opus", "aac", "mp3", "flac"):
        plan = plan_encode(src(codec, 160), PROFILES["original"])
        assert plan.action == "passthrough"
        assert plan.ffmpeg_args == []
        assert plan.lossless_result is True


def test_hi_res_is_resampled_because_mp3_cannot_exceed_48k():
    assert target_sample_rate(44100) is None
    assert target_sample_rate(48000) is None
    assert target_sample_rate(96000) == 48000
    assert target_sample_rate(88200) == 44100
    plan = plan_encode(src("flac", rate=96000), PROFILES["transparent"])
    assert "-ar" in plan.ffmpeg_args
    assert plan.ffmpeg_args[plan.ffmpeg_args.index("-ar") + 1] == "48000"


def test_multichannel_is_downmixed_to_stereo():
    plan = plan_encode(src("flac", channels=6), PROFILES["transparent"])
    assert "-ac" in plan.ffmpeg_args and "2" in plan.ffmpeg_args


def test_vbr_profiles_write_a_xing_header_for_car_seeking():
    plan = plan_encode(src("opus", 160), PROFILES["transparent"])
    assert "-write_xing" in plan.ffmpeg_args


def test_unknown_bitrate_mp3_is_still_copied():
    assert plan_encode(src("mp3", None), PROFILES["transparent"]).action == "remux"


def test_format_selector_asks_for_audio_only_and_soundcloud_originals():
    selector = format_selector("transparent")
    assert selector.startswith("download/")
    assert "bestaudio" in selector


def test_ffprobe_reads_a_real_file(audio_fixtures):
    info = ffprobe_audio(audio_fixtures["mp3_128"])
    assert info.codec == "mp3"
    assert info.is_mp3 and not info.is_lossless
    assert 100 < (info.bitrate_kbps or 0) < 200
    assert info.sample_rate == 44100
    assert info.duration == pytest.approx(4.0, abs=0.3)


def test_ffprobe_on_a_missing_file_does_not_raise(tmp_path):
    info = ffprobe_audio(tmp_path / "nope.mp3")
    assert info.codec == "unknown"


def test_helpers():
    assert human_duration(None) == "--:--"
    assert human_duration(75) == "1:15"
    assert human_duration(3725) == "1:02:05"
    assert estimate_size_mb(300, PROFILES["mp3_320"]) == pytest.approx(11.44, abs=0.1)
    assert estimate_size_mb(None, PROFILES["mp3_320"]) is None
