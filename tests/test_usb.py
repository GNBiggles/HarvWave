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


# ------------------------------------------------- one song, one copy of it

def test_exporting_into_the_folder_the_music_is_in_is_refused(tracks, tmp_path):
    """The bug this guards: the output folder and the USB target set to the
    same place. Every song is copied next to itself under a numbered name, so
    one song becomes two and the stereo plays it twice."""
    library = tracks[0].parent
    with pytest.raises(ValueError) as raised:
        usb.export(tracks, library, subfolder="")
    assert "already in" in str(raised.value)
    # Refused before anything was written, not halfway through.
    assert sorted(p.name for p in library.glob("*.mp3")) == sorted(p.name for p in tracks)


def test_the_refusal_happens_even_when_only_one_file_lives_there(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    stray = stick / "Music"
    stray.mkdir()
    shutil.copy2(tracks[0], stray / tracks[0].name)
    with pytest.raises(ValueError):
        usb.export(tracks + [stray / tracks[0].name], stick)


def test_a_folder_of_its_own_is_still_fine(tracks, tmp_path):
    """The guard must not fire on the ordinary case: a destination that merely
    sits beside the library rather than being it."""
    stick = tmp_path / "USB"
    stick.mkdir()
    assert len(usb.export(tracks, stick).copied) == 3


def test_the_same_file_listed_twice_is_copied_once(tracks, tmp_path):
    """A song queued again after the list was cleared finishes as a second job
    with the same output path, so the same file arrives here twice."""
    stick = tmp_path / "USB"
    stick.mkdir()
    result = usb.export([tracks[0], tracks[1], tracks[0]], stick)
    assert len(result.copied) == 2
    assert len(list((stick / "Music").glob("*.mp3"))) == 2


def test_a_duplicate_is_caught_however_the_path_is_spelt(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    roundabout = tracks[0].parent / ".." / tracks[0].parent.name / tracks[0].name
    result = usb.export([tracks[0], roundabout], stick)
    assert len(result.copied) == 1


def test_a_missing_file_named_twice_is_only_reported_once(tracks, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    gone = tmp_path / "library" / "nowhere.mp3"
    result = usb.export([tracks[0], gone, gone], stick)
    assert len(result.failed) == 1
