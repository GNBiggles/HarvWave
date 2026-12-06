"""Pick the right upload for a known recording.

When a track comes from a catalogue (Apple Music) HarvWave has to find the same
recording on a source it can read. Search results are full of traps: karaoke
versions, "sped up" edits, nightcore, live takes, AI covers and hour-long mixes.
This module scores candidates so those lose.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .sources.base import Track

# Variants that are almost never what someone meant by a song title.
BAD_MARKERS = {
    "karaoke": 70, "instrumental": 60, "cover": 45, "ai cover": 80,
    "nightcore": 70, "sped up": 65, "speed up": 65, "slowed": 65,
    "reverb": 45, "8d audio": 70, "bass boosted": 55, "remix": 35,
    "mashup": 55, "live": 40, "concert": 35, "acoustic": 30,
    "tutorial": 80, "reaction": 90, "review": 70, "lesson": 70,
    "full album": 60, "greatest hits": 60, "mixtape": 40, "dj mix": 50,
    "1 hour": 85, "one hour": 85, "loop": 50, "extended": 30,
}
# Signals of an official, plain audio upload.
GOOD_MARKERS = {"official audio": 25, "official music video": 8, "audio": 6, "hq": 3}

_PAREN_NOISE = re.compile(
    r"\((?:official\s*)?(?:music\s*)?(?:video|audio|lyric[s]?|visuali[sz]er|hd|hq|4k)\)|"
    r"\[(?:official\s*)?(?:music\s*)?(?:video|audio|lyric[s]?|hd|hq|4k)\]",
    re.I,
)
_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    text = (text or "").lower()
    text = _PAREN_NOISE.sub(" ", text)
    text = _PUNCT.sub(" ", text)
    return _WS.sub(" ", text).strip()


def title_similarity(a: str, b: str) -> float:
    """0.0 - 1.0 similarity, generous about word order and extra words."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    overlap = len(ta & tb) / max(1, len(ta))
    return max(ratio, overlap * 0.95)


def duration_score(want: float | None, got: float | None) -> float:
    """Duration is the strongest signal that two uploads are the same recording."""
    if not want or not got:
        return 0.0
    diff = abs(want - got)
    if diff <= 2:
        return 45.0
    if diff <= 5:
        return 32.0
    if diff <= 10:
        return 12.0
    if diff <= 20:
        return -25.0
    if diff <= 60:
        return -70.0
    return -120.0


def score_candidate(want: Track, candidate: Track, *, query_text: str = "") -> float:
    """How well does `candidate` match the recording described by `want`?"""
    query_norm = normalize(query_text or f"{want.artist} {want.title}")
    cand_title = candidate.title or ""
    cand_norm = normalize(cand_title)
    uploader_norm = normalize(candidate.uploader or candidate.artist or "")

    score = 0.0
    score += title_similarity(want.title, cand_title) * 45.0
    score += duration_score(want.duration, candidate.duration)

    artist_norm = normalize(want.artist)
    if artist_norm:
        if artist_norm in cand_norm or artist_norm in uploader_norm:
            score += 22.0
        else:
            # Partial credit when at least one surname/word lines up.
            words = [w for w in artist_norm.split() if len(w) > 2]
            if words and any(w in cand_norm or w in uploader_norm for w in words):
                score += 10.0
            else:
                score -= 12.0

    # Penalise unwanted variants, unless the user actually asked for them.
    for marker, penalty in BAD_MARKERS.items():
        if marker in cand_norm and marker not in query_norm and marker not in normalize(want.title):
            score -= penalty
    for marker, bonus in GOOD_MARKERS.items():
        if marker in cand_norm:
            score += bonus

    # YouTube's auto-generated "<Artist> - Topic" channels are the label's own
    # audio-only uploads: the cleanest source available for a catalogue track.
    if candidate.uploader.endswith("- Topic") or " - topic" in uploader_norm:
        score += 28.0
    if "vevo" in uploader_norm:
        score += 12.0
    if candidate.extra.get("live"):
        score -= 60.0

    views = candidate.extra.get("view_count") or 0
    if views > 1_000_000:
        score += 6.0
    elif views > 50_000:
        score += 3.0
    return score


MATCH_THRESHOLD = 30.0


def best_match(want: Track, candidates: list[Track], *, query_text: str = "") -> tuple[Track | None, float]:
    """Return the best candidate and its score, or (None, best_score) if too weak."""
    best, best_score = None, float("-inf")
    for cand in candidates:
        s = score_candidate(want, cand, query_text=query_text)
        if s > best_score:
            best, best_score = cand, s
    if best is None or best_score < MATCH_THRESHOLD:
        return None, best_score if best else 0.0
    return best, best_score
