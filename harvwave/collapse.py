"""One row per recording.

A search for "blue monday" reaches YouTube, SoundCloud and the Apple Music
catalogue, so the same song comes back three times. Showing all three asks
the person to make a choice they have no way to make - the rows look
identical, and the difference that matters (which file actually downloads,
and how it is tagged) is invisible from the list.

So the rows are folded into one. The audio comes from whichever source is
most likely to hand over a clean file, and the tags come from whichever
source knows the most about the recording - usually the catalogue entry,
which has the real artist and title rather than "ARTIST - Title (Official
Video) [HD]". The sources that lost are kept on the winner, so the UI can
say what else was available.
"""

from __future__ import annotations

from harvwave.matching import normalize, score_candidate
from harvwave.sources.base import Track

# Words a channel adds to the artist's name. "NewOrderVEVO", "New Order -
# Topic" and "New Order Official" are all the same artist, and a key that
# cannot see that leaves the duplicate rows the fold is meant to remove.
_CHANNEL_NOISE = (
    "vevo", "official", "officiel", "topic", "records", "recordings",
    "music", "channel", "tv", "hd",
)

# Tags worth borrowing from a twin when the chosen source left them blank.
_BORROWED = (
    "artist", "album", "album_artist", "year", "genre",
    "track_no", "track_total", "disc_no",
    # A twin's running time is better than none at all, and a row with no
    # length shown looks broken next to the ones that have it.
    "duration",
)


def _squash(text: str) -> str:
    """Normalise and drop the spaces, so "New Order" meets "NewOrder"."""
    return "".join(normalize(text).split())


def _artist_key(track: Track) -> str:
    """The artist, as far as it can be trusted.

    A catalogue entry names the artist outright. An upload often does not:
    the artist is either glued to the front of the title, or only in the
    channel name, where it carries a marketing word.
    """
    if track.artist:
        return _squash(track.artist)
    # "New Order - Blue Monday" is the near-universal upload convention.
    head, sep, _ = (track.title or "").partition(" - ")
    if sep and head.strip():
        return _squash(head)
    squashed = _squash(track.uploader)
    for word in _CHANNEL_NOISE:
        squashed = squashed.replace(word, "")
    return squashed


def recording_key(track: Track) -> str:
    """Identifies a recording across sources: artist plus title, noise removed.

    Deliberately blunt about punctuation, spacing and channel branding, and
    deliberately literal about anything that marks a different performance -
    live, remix, acoustic - because merging two different recordings is a
    worse mistake than showing one song twice.
    """
    artist = _artist_key(track)
    title = _squash(track.title)
    if not title:
        return ""
    # YouTube titles are usually "Artist - Title"; strip the artist so they
    # line up with a catalogue hit that keeps the two fields apart.
    if artist and title.startswith(artist) and len(title) > len(artist):
        title = title[len(artist):]
    if not title:
        return ""
    return f"{artist}|{title}"


def _reference(group: list[Track]) -> Track:
    """The member whose metadata we trust - the catalogue entry if there is one.

    A catalogue hit is editorial data: the artist and title are the ones on
    the record. Everything else is a filename someone typed into an upload
    form, so it is only the reference when nothing better is in the group.
    """
    catalogue = [t for t in group if t.needs_resolve and t.artist and t.title]
    if catalogue:
        return catalogue[0]
    with_artist = [t for t in group if t.artist]
    return (with_artist or group)[0]


def _pick_audio(group: list[Track], reference: Track, query_text: str) -> Track:
    """Which member actually gets downloaded."""
    # A catalogue entry has no URL until it is resolved, which is one more
    # step that can fail or land on the wrong upload. Prefer a source that
    # already holds the audio, and fall back to the catalogue only if it is
    # all we have.
    playable = [t for t in group if not t.needs_resolve]
    if not playable:
        return group[0]
    if len(playable) == 1:
        return playable[0]
    # score_candidate already knows how to spot karaoke, live versions,
    # sped-up edits and label uploads, so reuse it rather than guess again.
    return max(playable, key=lambda t: score_candidate(reference, t, query_text=query_text))


def _borrow_tags(primary: Track, reference: Track) -> None:
    """Fill the chosen track's blanks from the reference, in place."""
    if primary is reference:
        return
    for name in _BORROWED:
        if not getattr(primary, name, None) and getattr(reference, name, None):
            setattr(primary, name, getattr(reference, name))
    # A catalogue title is the real one. "New Order - Blue Monday (Official
    # Video) [HD]" is not, and it ends up in the filename and on the car's
    # display, so prefer the clean one when a catalogue twin agrees.
    if reference.needs_resolve and reference.title:
        primary.title = reference.title
    # Catalogue artwork is square and sized for a player; a video thumbnail
    # is 16:9 and has to be cropped.
    if reference.artwork_url and not primary.artwork_url:
        primary.artwork_url = reference.artwork_url


def collapse(tracks: list[Track], *, query_text: str = "") -> list[Track]:
    """Fold per-source duplicates into one row each, keeping the input order."""
    groups: dict[str, list[Track]] = {}
    order: list[str] = []
    loose: list[Track] = []

    for track in tracks:
        key = recording_key(track)
        if not key:
            # Nothing to match on - leave it alone rather than merge blindly.
            loose.append(track)
            continue
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(track)

    collapsed: list[Track] = []
    for key in order:
        group = groups[key]
        if len(group) == 1:
            collapsed.append(group[0])
            continue
        reference = _reference(group)
        primary = _pick_audio(group, reference, query_text)
        _borrow_tags(primary, reference)
        primary.extra = dict(primary.extra)
        primary.extra["alternates"] = [
            {"provider": t.provider, "id": t.id, "title": t.title, "url": t.url}
            for t in group if t is not primary
        ]
        collapsed.append(primary)

    return collapsed + loose
