"""Tags have to be readable by car stereos, which means ID3v2.3."""
import shutil

import pytest

from harvwave.tags import TrackTags, prepare_cover, read_mp3_summary, write_mp3_tags


@pytest.fixture
def mp3(tmp_path, audio_fixtures):
    target = tmp_path / "track.mp3"
    shutil.copy2(audio_fixtures["mp3_128"], target)
    return target


def test_tags_are_written_as_id3v2_3(mp3):
    write_mp3_tags(mp3, TrackTags(title="Title", artist="Artist", album="Album", year="1983",
                                  track_no=3, track_total=9, genre="Synthpop"))
    summary = read_mp3_summary(mp3)
    assert summary["id3_version"].startswith("2.3"), "older head units cannot read ID3v2.4"
    assert summary["title"] == "Title"
    assert summary["artist"] == "Artist"
    assert summary["album"] == "Album"
    assert summary["track"] == "3/9"
    assert summary["year"] == "1983"
    assert summary["genre"] == "Synthpop"


def test_unicode_tags_survive(mp3):
    write_mp3_tags(mp3, TrackTags(title="Café del Mar", artist="Energy 52 — Björk"))
    summary = read_mp3_summary(mp3)
    assert summary["title"] == "Café del Mar"
    assert "Björk" in summary["artist"]


def test_cover_art_is_embedded_and_cropped_square(mp3, cover_png):
    write_mp3_tags(mp3, TrackTags(title="T", artist="A"), cover_png)
    assert read_mp3_summary(mp3)["has_cover"] is True

    prepared = prepare_cover(cover_png)
    assert prepared is not None
    blob, mime = prepared
    assert mime == "image/jpeg"
    from io import BytesIO
    from PIL import Image
    image = Image.open(BytesIO(blob))
    assert image.width == image.height, "a 16:9 thumbnail must be cropped, not letterboxed"
    assert image.width <= 600
    assert len(blob) < 300_000, "oversized artwork trips up some head units"


def test_broken_cover_data_is_ignored_rather_than_fatal(mp3):
    assert prepare_cover(b"not an image at all") is None
    write_mp3_tags(mp3, TrackTags(title="T", artist="A"), b"not an image at all")
    assert read_mp3_summary(mp3)["title"] == "T"


def test_empty_cover_is_ignored(mp3):
    assert prepare_cover(b"") is None


def test_replaygain_tags_are_written_without_touching_audio(mp3):
    before = mp3.read_bytes()
    write_mp3_tags(mp3, TrackTags(title="T", artist="A"), replaygain_db=-4.25)
    from mutagen.id3 import ID3
    frames = {f.desc.lower(): f.text[0] for f in ID3(mp3).getall("TXXX")}
    assert frames["replaygain_track_gain"] == "-4.25 dB"
    assert len(mp3.read_bytes()) != len(before)  # tag added, audio untouched (checked in test_convert)


def test_writing_tags_twice_does_not_duplicate_frames(mp3):
    write_mp3_tags(mp3, TrackTags(title="First", artist="A"))
    write_mp3_tags(mp3, TrackTags(title="Second", artist="A"))
    from mutagen.id3 import ID3
    assert len(ID3(mp3).getall("TIT2")) == 1
    assert read_mp3_summary(mp3)["title"] == "Second"


def test_source_url_is_recorded_for_traceability(mp3):
    write_mp3_tags(mp3, TrackTags(title="T", artist="A", source_url="https://example.invalid/watch?v=x"))
    from mutagen.id3 import ID3
    frames = {f.desc: f.text[0] for f in ID3(mp3).getall("TXXX")}
    assert frames["HARVWAVE_SOURCE"].endswith("v=x")
