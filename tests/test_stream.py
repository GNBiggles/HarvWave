"""Choosing something a browser can actually play, and handing it on.

No network here: yt-dlp's answer is a dictionary, so the part worth testing -
which of a dozen formats gets picked, and what happens when none of them will
do - is testable on its own.
"""
from __future__ import annotations

import time

import pytest

from harvwave import stream


def fmt(**kw) -> dict:
    """A format entry with the fields yt-dlp always supplies."""
    base = {
        "url": "https://example.test/audio",
        "acodec": "mp4a.40.2",
        "vcodec": "none",
        "protocol": "https",
        "ext": "m4a",
        "abr": 128,
    }
    base.update(kw)
    return base


# ------------------------------------------------------------ what is usable

def test_a_video_stream_is_not_audio():
    """Taking one would mean fetching the picture to hear the sound."""
    assert not stream._usable(fmt(vcodec="avc1.4d401f"))


def test_a_silent_stream_is_not_audio():
    assert not stream._usable(fmt(acodec="none"))


@pytest.mark.parametrize("protocol", ["m3u8", "m3u8_native", "dash", "http_dash_segments", "ism"])
def test_segmented_streams_are_refused(protocol):
    """An <audio> tag cannot play a manifest, and stitching one together here
    would be doing the converter's job twice."""
    assert not stream._usable(fmt(protocol=protocol))


def test_a_plain_audio_stream_is_usable():
    assert stream._usable(fmt())


def test_a_format_with_no_url_is_useless():
    assert not stream._usable(fmt(url=""))


# -------------------------------------------------------------- the choosing

def test_aac_is_preferred_over_opus_even_at_a_lower_bitrate():
    """Codec support comes first: a stream that will not decode is worth
    nothing, however good its bitrate."""
    chosen = stream._pick_format({"formats": [
        fmt(acodec="opus", ext="webm", abr=160),
        fmt(acodec="mp4a.40.2", ext="m4a", abr=128),
    ]})
    assert chosen["ext"] == "m4a"


def test_the_better_bitrate_wins_within_one_codec():
    chosen = stream._pick_format({"formats": [
        fmt(abr=64), fmt(abr=256), fmt(abr=128),
    ]})
    assert chosen["abr"] == 256


def test_video_and_segmented_formats_are_passed_over():
    chosen = stream._pick_format({"formats": [
        fmt(vcodec="avc1", abr=320),
        fmt(protocol="m3u8_native", abr=320),
        fmt(abr=96),
    ]})
    assert chosen["abr"] == 96


def test_nothing_playable_says_so_rather_than_failing_obscurely():
    with pytest.raises(stream.StreamError) as raised:
        stream._pick_format({"formats": [fmt(protocol="m3u8_native"), fmt(vcodec="avc1")]})
    assert "segmented" in str(raised.value)


def test_no_formats_at_all_is_the_same_answer():
    with pytest.raises(stream.StreamError):
        stream._pick_format({})


# --------------------------------------------------------------- mime types

@pytest.mark.parametrize("ext,expected", [
    ("m4a", "audio/mp4"),
    ("mp4", "audio/mp4"),
    ("webm", "audio/webm"),
    ("mp3", "audio/mpeg"),
    ("ogg", "audio/ogg"),
])
def test_mime_follows_the_container(ext, expected):
    assert stream._mime_for(fmt(ext=ext)) == expected


def test_an_unknown_container_falls_back_to_the_codec():
    assert stream._mime_for(fmt(ext="bin", acodec="mp4a.40.2")) == "audio/mp4"
    assert stream._mime_for(fmt(ext="bin", acodec="opus")) == "audio/webm"


# ------------------------------------------------------------------- tokens

def test_a_token_hands_back_what_was_stored():
    token = stream._remember(stream.Playable(url="https://example.test/a"))
    try:
        found = stream.lookup(token)
        assert found is not None and found.url == "https://example.test/a"
    finally:
        stream.forget(token)


def test_an_unknown_token_is_simply_absent():
    assert stream.lookup("not-a-token") is None


def test_an_expired_token_is_dropped_rather_than_served():
    """The URL behind it has expired too, so serving it would only 403."""
    playable = stream.Playable(url="https://example.test/old")
    playable.created_at = time.monotonic() - stream.TOKEN_TTL - 1
    token = stream._remember(playable)
    assert stream.lookup(token) is None


def test_the_store_does_not_grow_without_limit():
    """One song is listened to at a time; this is not a cache of the web."""
    tokens = [stream._remember(stream.Playable(url=f"https://example.test/{i}"))
              for i in range(stream.MAX_TOKENS + 8)]
    try:
        assert len(stream._tokens) <= stream.MAX_TOKENS
        # The most recent is the one being played, so it has to survive.
        assert stream.lookup(tokens[-1]) is not None
    finally:
        for token in tokens:
            stream.forget(token)
