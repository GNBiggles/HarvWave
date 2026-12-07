"""The same song from three sources should be one row."""

from harvwave.collapse import collapse, recording_key
from harvwave.sources.base import Track


def yt(title, **kw):
    return Track(id="youtube:" + title, provider="youtube", title=title,
                 url="https://y/" + title, duration=449.0, **kw)


def sc(title, **kw):
    return Track(id="soundcloud:" + title, provider="soundcloud", title=title,
                 url="https://s/" + title, duration=449.0, **kw)


def apple(title, artist, **kw):
    return Track(id="applemusic:" + title, provider="applemusic", title=title,
                 artist=artist, duration=449.0, needs_resolve=True, **kw)


def test_one_row_per_recording():
    rows = collapse([
        yt("New Order - Blue Monday", uploader="NewOrderVEVO"),
        apple("Blue Monday", "New Order", album="Substance"),
        sc("New Order - Blue Monday"),
    ], query_text="blue monday")
    assert len(rows) == 1
    assert len(rows[0].extra["alternates"]) == 2


def test_audio_comes_from_a_playable_source():
    """A catalogue hit has no URL yet, so it must not win the audio."""
    rows = collapse([
        apple("Blue Monday", "New Order"),
        yt("New Order - Blue Monday", uploader="New Order - Topic"),
    ], query_text="blue monday")
    assert rows[0].provider == "youtube"
    assert rows[0].url
    assert not rows[0].needs_resolve


def test_catalogue_only_hit_survives_on_its_own():
    rows = collapse([apple("Blue Monday", "New Order")])
    assert len(rows) == 1
    assert rows[0].needs_resolve


def test_tags_are_borrowed_from_the_catalogue_twin():
    """The clean title and album go on the file, not the upload's filename."""
    rows = collapse([
        yt("New Order - Blue Monday (Official Video) [HD]"),
        apple("Blue Monday", "New Order", album="Substance", year="1987"),
    ], query_text="blue monday")
    row = rows[0]
    assert row.provider == "youtube"
    assert row.title == "Blue Monday"
    assert row.artist == "New Order"
    assert row.album == "Substance"
    assert row.year == "1987"


def test_the_better_upload_wins():
    """Between two playable uploads, the label's own channel should win."""
    rows = collapse([
        Track(id="youtube:reup", provider="youtube", title="Blue Monday",
              artist="New Order", url="https://y/reup", duration=449.0,
              uploader="80s Bangers Reuploads"),
        Track(id="youtube:topic", provider="youtube", title="Blue Monday",
              artist="New Order", url="https://y/topic", duration=449.0,
              uploader="New Order - Topic"),
    ], query_text="blue monday")
    assert len(rows) == 1
    assert rows[0].uploader == "New Order - Topic"


def test_a_different_performance_is_not_the_same_recording():
    """Live and karaoke takes stay their own rows - merging them hides a choice."""
    rows = collapse([
        yt("Blue Monday", artist="New Order"),
        yt("Blue Monday (live at Reading)", artist="New Order"),
        yt("Blue Monday (karaoke version)", artist="New Order"),
    ], query_text="blue monday")
    assert len(rows) == 3


def test_different_songs_are_left_alone():
    rows = collapse([
        yt("Blue Monday", artist="New Order"),
        yt("Temptation", artist="New Order"),
        yt("True Faith", artist="New Order"),
    ])
    assert len(rows) == 3


def test_different_artists_same_title_are_left_alone():
    rows = collapse([
        yt("Crazy", artist="Gnarls Barkley"),
        yt("Crazy", artist="Patsy Cline"),
    ])
    assert len(rows) == 2


def test_input_order_is_kept():
    rows = collapse([
        yt("Temptation", artist="New Order"),
        yt("Blue Monday", artist="New Order"),
        sc("Blue Monday", artist="New Order"),
    ])
    assert [r.title for r in rows] == ["Temptation", "Blue Monday"]


def test_untitled_rows_are_never_merged():
    rows = collapse([Track(id="a", provider="youtube", title=""),
                     Track(id="b", provider="youtube", title="")])
    assert len(rows) == 2


def test_recording_key_ignores_the_artist_prefix():
    assert recording_key(yt("New Order - Blue Monday", artist="New Order")) \
        == recording_key(apple("Blue Monday", "New Order"))


def test_collapsing_does_not_mutate_the_alternates():
    a = apple("Blue Monday", "New Order", album="Substance")
    rows = collapse([yt("New Order - Blue Monday"), a])
    assert a.album == "Substance"
    assert "alternates" not in a.extra
    assert rows[0].extra["alternates"][0]["provider"] == "applemusic"
def test_a_running_time_is_borrowed_when_the_chosen_row_has_none():
    """Every row shows its length, so one blank cell among them reads as a
    fault rather than as an unknown."""
    upload = yt("New Order - Blue Monday", uploader="NewOrderVEVO")
    upload.duration = None
    rows = collapse([
        upload,
        apple("Blue Monday", "New Order", album="Substance"),
    ], query_text="blue monday")
    assert len(rows) == 1
    assert rows[0].duration == 449.0


def test_a_known_running_time_is_never_overwritten():
    """The upload is what gets played, so its own length is the honest one."""
    upload = yt("New Order - Blue Monday", uploader="NewOrderVEVO")
    upload.duration = 462.0
    rows = collapse([upload, apple("Blue Monday", "New Order")], query_text="blue monday")
    assert rows[0].duration == 462.0
