"""Copying onto a stick the way a car stereo expects to find it."""
import shutil

import pytest

from harvwave import usb
from harvwave.tags import TrackTags, write_mp3_tags


@pytest.fixture
def tracks(tmp_path, audio_fixtures):
    source = tmp_path / "library"
    source.mkdir()
    made = []
    for artist, album, title in [
        ("New Order", "Substance", "Blue Monday"),
        ("New Order", "Substance", "Temptation"),
        ("Aphex Twin", "Selected Ambient Works", "Xtal"),
    ]:
        path = source / f"{artist} - {title}.mp3"
        shutil.copy2(audio_fixtures["mp3_128"], path)
        write_mp3_tags(path, TrackTags(title=title, artist=artist, album=album, album_artist=artist))
        made.append(path)
    return made


def test_flat_layout_numbers_files_in_play_order(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    result = usb.export(tracks, stick)
    assert len(result.copied) == 3
    names = sorted(p.name for p in (stick / "Music").glob("*.mp3"))
    assert names[0].startswith("001 - ")
    assert all(n[:3].isdigit() for n in names)
    assert (stick / "Music" / "HarvWave.m3u").is_file()


def test_artist_layout_reads_the_tags(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    usb.export(tracks, stick, layout="artist")
    assert (stick / "Music" / "New Order").is_dir()
    assert (stick / "Music" / "Aphex Twin").is_dir()
    assert len(list((stick / "Music" / "New Order").glob("*.mp3"))) == 2


def test_artist_album_layout(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    usb.export(tracks, stick, layout="artist-album")
    assert (stick / "Music" / "New Order" / "Substance").is_dir()


def test_playlist_lists_every_copied_file(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    result = usb.export(tracks, stick, layout="artist")
    lines = (stick / "Music" / "HarvWave.m3u").read_text().splitlines()
    assert lines[0] == "#EXTM3U"
    assert len(lines) == 4
    assert all("/" in line for line in lines[1:])


def test_copying_twice_skips_what_is_already_there(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    usb.export(tracks, stick)
    again = usb.export(tracks, stick)
    assert len(again.copied) == 0
    assert len(again.skipped) == 3


def test_a_missing_source_file_is_reported_not_fatal(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    tracks[0].unlink()
    result = usb.export(tracks, stick)
    assert len(result.copied) == 2
    assert len(result.failed) == 1
    assert "no longer exists" in result.failed[0]["error"]


def test_exporting_to_a_path_that_is_not_mounted_fails_clearly(tracks, tmp_path):
    with pytest.raises(FileNotFoundError):
        usb.export(tracks, tmp_path / "not-plugged-in")


def test_no_subfolder_writes_to_the_root(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    usb.export(tracks, stick, subfolder="")
    assert list(stick.glob("*.mp3"))


def test_numbering_can_be_switched_off(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    usb.export(tracks, stick, number_prefix=False)
    assert not any(p.name[:3].isdigit() for p in (stick / "Music").glob("*.mp3"))


def test_drive_listing_never_raises():
    assert isinstance(usb.list_removable_drives(), list)
