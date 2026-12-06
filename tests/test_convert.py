"""End-to-end conversion with only the network hop stubbed out."""
import shutil
import subprocess
from pathlib import Path

import pytest

from harvwave import config, convert, library
from harvwave.sources.base import Track
from harvwave.tags import read_mp3_summary


def decoded_md5(path: Path) -> str:
    """md5 of the decoded PCM: identical means the audio was not re-encoded."""
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "md5", "-"],
        capture_output=True, text=True, check=True, timeout=120,
    ).stdout.strip()


@pytest.fixture
def settings(tmp_path):
    return config.Settings(output_dir=str(tmp_path / "out"), embed_artwork=False, skip_existing=False)


@pytest.fixture
def fake_source(monkeypatch, audio_fixtures):
    """Replace the download with a local file, leaving the rest of the pipeline real."""
    def install(kind: str, info: dict | None = None):
        def fake_download(track, dest, settings, progress_cb=convert._noop):
            target = Path(dest) / audio_fixtures[kind].name
            shutil.copy2(audio_fixtures[kind], target)
            progress_cb("downloading", 1.0, "stub")
            return target, info or {"id": "stub", "title": track.title}
        monkeypatch.setattr(convert, "download_audio", fake_download)
    return install


def track(**kwargs):
    base = dict(id="youtube:abc123", provider="youtube", title="Blue Monday", artist="New Order",
                album="Power, Corruption & Lies", year="1983", genre="Synthpop", track_no=4,
                track_total=8, url="https://example.invalid/watch?v=abc123")
    base.update(kwargs)
    return Track(**base)


def test_mp3_source_arrives_bit_identical(fake_source, settings, audio_fixtures):
    fake_source("mp3_128")
    result = convert.convert_track(track(), settings)
    assert result.plan.action == "remux"
    assert result.output_path.exists()
    assert decoded_md5(result.output_path) == decoded_md5(audio_fixtures["mp3_128"]), \
        "the MP3 passthrough re-encoded the audio"


def test_opus_source_is_encoded_and_tagged(fake_source, settings):
    fake_source("opus")
    result = convert.convert_track(track(), settings)
    assert result.plan.action == "encode"
    summary = read_mp3_summary(result.output_path)
    assert summary["id3_version"].startswith("2.3")
    assert summary["title"] == "Blue Monday"
    assert summary["artist"] == "New Order"
    assert summary["track"] == "4/8"
    assert summary["year"] == "1983"


def test_output_filename_follows_the_pattern(fake_source, settings):
    fake_source("opus")
    settings = settings.merged({"naming_pattern": "{track} - {artist} - {title}"})
    result = convert.convert_track(track(), settings)
    assert result.output_path.name == "04 - New Order - Blue Monday.mp3"


def test_folder_per_artist(fake_source, settings):
    fake_source("opus")
    result = convert.convert_track(track(), settings.merged({"folder_per_artist": True}))
    assert result.output_path.parent.name == "New Order"


def test_keep_original_profile_copies_the_source_byte_for_byte(fake_source, settings, audio_fixtures):
    fake_source("opus")
    result = convert.convert_track(track(), settings.merged({"profile": "original"}))
    assert result.output_path.suffix == ".opus"
    assert result.output_path.read_bytes() == audio_fixtures["opus"].read_bytes()
    assert any("only written for MP3" in w for w in result.warnings)


def test_hi_res_flac_is_resampled_to_something_mp3_can_hold(fake_source, settings):
    fake_source("flac_hires")
    result = convert.convert_track(track(), settings)
    assert read_mp3_summary(result.output_path)["sample_rate"] == 48000


def test_youtube_style_title_has_the_artist_prefix_stripped(fake_source, settings):
    fake_source("opus")
    result = convert.convert_track(
        track(title="New Order - Blue Monday", album="", track_no=None, track_total=None), settings)
    assert read_mp3_summary(result.output_path)["title"] == "Blue Monday"


def test_already_converted_tracks_are_skipped_the_second_time(fake_source, settings):
    fake_source("opus")
    settings = settings.merged({"skip_existing": True})
    first = convert.convert_track(track(), settings)
    assert not first.skipped
    second = convert.convert_track(track(), settings)
    assert second.skipped and second.output_path == first.output_path
    assert library.count() == 1


def test_deleting_the_file_lets_it_be_converted_again(fake_source, settings):
    fake_source("opus")
    settings = settings.merged({"skip_existing": True})
    first = convert.convert_track(track(), settings)
    first.output_path.unlink()
    assert not convert.convert_track(track(), settings).skipped


def test_two_different_songs_do_not_overwrite_each_other(fake_source, settings):
    fake_source("opus")
    a = convert.convert_track(track(), settings)
    b = convert.convert_track(track(id="youtube:zzz", url="https://example.invalid/watch?v=zzz"), settings)
    assert a.output_path != b.output_path
    assert a.output_path.exists() and b.output_path.exists()


def test_gain_tags_are_measured_and_written(fake_source, settings):
    fake_source("opus")
    result = convert.convert_track(track(), settings.merged({"write_gain_tags": True}))
    from mutagen.id3 import ID3
    frames = {f.desc.lower(): f.text[0] for f in ID3(result.output_path).getall("TXXX")}
    assert "replaygain_track_gain" in frames
    assert frames["replaygain_track_gain"].endswith("dB")


def test_cancelling_midway_raises_rather_than_leaving_a_part_file(fake_source, settings):
    fake_source("opus")
    with pytest.raises(convert.ConvertError, match="Cancelled"):
        convert.convert_track(track(), settings, cancelled=lambda: True)
    out = Path(settings.output_dir)
    assert not list(out.glob("*")) or all(p.is_dir() for p in out.glob("*"))


def test_a_track_with_no_url_fails_clearly(settings):
    with pytest.raises(convert.ConvertError):
        convert.download_audio(track(url=""), Path(settings.output_dir), settings)


def test_resolve_failure_tells_the_user_what_to_do(monkeypatch, settings):
    monkeypatch.setattr(convert.ytdlp_search, "search_youtube", lambda q, limit=8: [])
    monkeypatch.setattr(convert.ytdlp_search, "search_soundcloud", lambda q, limit=8: [])
    catalogue = track(id="applemusic:1", provider="applemusic", url="", needs_resolve=True)
    with pytest.raises(convert.ConvertError, match="direct link"):
        convert.convert_track(catalogue, settings)


def test_catalogue_track_is_resolved_then_converted(monkeypatch, fake_source, settings):
    fake_source("opus")
    found = Track(id="youtube:real", provider="youtube", title="Blue Monday",
                  uploader="New Order - Topic", duration=270.0,
                  url="https://example.invalid/watch?v=real")
    monkeypatch.setattr(convert.ytdlp_search, "search_youtube", lambda q, limit=8: [found])
    monkeypatch.setattr(convert.ytdlp_search, "search_soundcloud", lambda q, limit=8: [])
    catalogue = track(id="applemusic:1", provider="applemusic", url="", needs_resolve=True, duration=270.0)
    result = convert.convert_track(catalogue, settings)
    assert result.resolved_url.endswith("v=real")
    # Apple's metadata must win over the YouTube upload's own title.
    summary = read_mp3_summary(result.output_path)
    assert summary["album"] == "Power, Corruption & Lies"
    assert summary["track"] == "4/8"


def test_friendly_messages_for_the_common_download_failures():
    assert "not a bot" in convert._friendly_download_error(
        Exception("ERROR: Sign in to confirm you're not a bot"))
    assert "private" in convert._friendly_download_error(Exception("ERROR: Private video")).lower()
    assert "rate-limiting" in convert._friendly_download_error(Exception("HTTP Error 429: Too Many Requests"))
    assert "DRM" in convert._friendly_download_error(Exception("This stream is DRM protected"))
    assert convert._friendly_download_error(Exception("ERROR: something odd")) == "something odd"


def test_loudness_measurement_on_real_audio(audio_fixtures):
    lufs = convert.measure_loudness(audio_fixtures["mp3_128"])
    assert lufs is not None and -40 < lufs < 0


def test_loudness_measurement_on_rubbish_returns_none(tmp_path):
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"not audio")
    assert convert.measure_loudness(junk) is None
