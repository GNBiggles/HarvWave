"""Filenames have to survive FAT32 and 15-year-old head units."""
import pytest

from harvwave.names import ascii_fold, fat32_safe, sanitize, track_filename, unique_path


@pytest.mark.parametrize("raw", ['a/b', 'a\\b', 'a:b', 'a*b', 'a?b', 'a"b', 'a<b', 'a>b', 'a|b'])
def test_illegal_characters_are_replaced(raw):
    assert not any(c in sanitize(raw) for c in '<>:"/\\|?*')


def test_trailing_dots_and_spaces_go_away():
    assert sanitize("Song. ") == "Song"
    assert sanitize("  Song  ") == "Song"


def test_reserved_dos_names_are_escaped():
    assert sanitize("CON") == "_CON"
    assert sanitize("nul") == "_nul"


def test_names_are_capped_so_long_titles_do_not_break_the_filesystem():
    assert len(sanitize("x" * 400)) <= 64


def test_empty_input_still_yields_a_filename():
    assert sanitize("") == "untitled"
    assert sanitize("///") == "untitled"


def test_ascii_folding_keeps_the_name_readable():
    assert ascii_fold("Café del Mar") == "Cafe del Mar"
    assert ascii_fold("Björk & Sigur Rós") == "Bjork and Sigur Ros"
    assert ascii_fold("東京") == ""


def test_pattern_formatting():
    assert track_filename(title="Title", artist="Artist") == "Artist - Title.mp3"
    assert track_filename(title="T", artist="A", track_no=7,
                          pattern="{track} - {artist} - {title}") == "07 - A - T.mp3"


def test_missing_track_number_does_not_leave_a_dangling_separator():
    name = track_filename(title="T", artist="A", pattern="{track} - {artist} - {title}")
    assert name == "A - T.mp3"
    assert not name.startswith("-")


def test_a_bad_pattern_falls_back_instead_of_crashing():
    assert track_filename(title="T", artist="A", pattern="{nonsense}") == "A - T.mp3"


def test_suffix_is_respected_for_the_keep_original_profile():
    assert track_filename(title="T", artist="A", suffix=".opus").endswith(".opus")


def test_unique_path_never_overwrites(tmp_path):
    (tmp_path / "A - T.mp3").write_text("first")
    second = unique_path(tmp_path, "A - T.mp3")
    assert second.name == "A - T (2).mp3"
    second.write_text("second")
    assert unique_path(tmp_path, "A - T.mp3").name == "A - T (3).mp3"
    assert (tmp_path / "A - T.mp3").read_text() == "first"


def test_fat32_check():
    assert fat32_safe("Music/Artist/01 - Song.mp3")
    assert not fat32_safe("Music/bad:name.mp3")
    assert not fat32_safe("")
    assert not fat32_safe("a/" + "x" * 300)


def test_non_latin_titles_keep_their_identity_instead_of_all_becoming_untitled():
    a = track_filename(title="東京", artist="宇多田ヒカル", ascii_only=True)
    b = track_filename(title="渚", artist="宇多田ヒカル", ascii_only=True)
    assert a != b
    assert "untitled" not in a


def test_mixed_script_titles_still_fold_the_latin_part():
    name = track_filename(title="Café 東京", artist="Björk", ascii_only=True)
    assert name.startswith("Bjork - Cafe")
