"""Picking the right upload when a catalogue track has to be found elsewhere."""
from harvwave.matching import MATCH_THRESHOLD, best_match, normalize, score_candidate, title_similarity
from harvwave.sources.base import Track


def want(title="Blue Monday", artist="New Order", duration=270.0):
    return Track(id="applemusic:1", provider="applemusic", title=title, artist=artist,
                 duration=duration, needs_resolve=True)


def cand(title, uploader="Some Channel", duration=270.0, provider="youtube", views=0, live=False):
    return Track(id=f"youtube:{abs(hash(title)) % 9999}", provider=provider, title=title,
                 uploader=uploader, duration=duration, url="https://example.invalid/x",
                 extra={"view_count": views, "live": live})


def test_normalize_strips_the_usual_youtube_title_noise():
    assert normalize("Blue Monday (Official Video)") == "blue monday"
    assert normalize("Blue Monday [Official Audio]") == "blue monday"
    assert normalize("BLUE   MONDAY!!!") == "blue monday"


def test_title_similarity_is_order_tolerant():
    assert title_similarity("Blue Monday", "Blue Monday") == 1.0
    assert title_similarity("Blue Monday", "New Order - Blue Monday") > 0.8
    assert title_similarity("Blue Monday", "Completely Different Song") < 0.6


def test_the_official_topic_upload_wins_over_a_random_reupload():
    official = cand("Blue Monday", uploader="New Order - Topic")
    random_reup = cand("Blue Monday", uploader="MusicVault2011", views=500)
    assert score_candidate(want(), official) > score_candidate(want(), random_reup)


def test_karaoke_and_covers_lose_to_the_real_thing():
    real = cand("Blue Monday", uploader="New Order - Topic")
    for junk_title in [
        "Blue Monday (Karaoke Version)",
        "Blue Monday - Instrumental",
        "Blue Monday (AI cover)",
        "Blue Monday [sped up]",
        "Blue Monday - nightcore",
        "Blue Monday (8D AUDIO)",
        "Blue Monday bass boosted",
        "Blue Monday LIVE at Wembley",
        "How to play Blue Monday - guitar lesson",
        "Blue Monday REACTION",
    ]:
        junk = cand(junk_title, uploader="Whoever")
        assert score_candidate(want(), junk) < score_candidate(want(), real), junk_title


def test_a_wildly_wrong_duration_is_rejected():
    hour_long_mix = cand("Blue Monday", uploader="New Order - Topic", duration=3600.0)
    assert score_candidate(want(), hour_long_mix) < MATCH_THRESHOLD


def test_live_uploads_are_pushed_down():
    studio = cand("Blue Monday", uploader="New Order - Topic")
    live = cand("Blue Monday", uploader="New Order - Topic", live=True)
    assert score_candidate(want(), studio) > score_candidate(want(), live)


def test_the_user_asking_for_a_remix_removes_the_remix_penalty():
    remix = cand("Blue Monday (Hardfloor Remix)", duration=270.0)
    plain = score_candidate(want(), remix)
    asked = score_candidate(want(title="Blue Monday (Hardfloor Remix)"), remix,
                            query_text="New Order Blue Monday Hardfloor Remix")
    assert asked > plain


def test_best_match_picks_the_winner_and_refuses_rubbish():
    candidates = [
        cand("Totally Unrelated Track", duration=95.0),
        cand("Blue Monday", uploader="New Order - Topic"),
        cand("Blue Monday (Karaoke)", uploader="KaraokeKing"),
    ]
    match, score = best_match(want(), candidates)
    assert match is not None
    assert match.uploader == "New Order - Topic"
    assert score > MATCH_THRESHOLD

    nothing, _ = best_match(want(), [cand("Cooking With Steve", duration=800.0)])
    assert nothing is None


def test_best_match_on_an_empty_candidate_list():
    match, score = best_match(want(), [])
    assert match is None and score == 0.0


def test_a_different_artist_with_the_same_song_title_scores_lower():
    orig = cand("Blue Monday", uploader="New Order - Topic")
    other = cand("Blue Monday", uploader="Orgy - Topic")
    assert score_candidate(want(), orig) > score_candidate(want(), other)
