"""Queue behaviour: progress, cancelling, retrying, event fan-out."""
import threading
import time

import pytest

from harvwave import config
from harvwave.jobs import JobManager
from harvwave.sources.base import Track


def track(n=0):
    return Track(id=f"youtube:{n}", provider="youtube", title=f"Song {n}",
                 artist="Artist", url=f"https://example.invalid/{n}")


def wait_for(predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def manager(tmp_path, monkeypatch):
    settings = config.Settings(output_dir=str(tmp_path / "out"), concurrency=2, skip_existing=False)
    created = []

    def make(convert_impl):
        monkeypatch.setattr("harvwave.jobs.convert_track", convert_impl)
        mgr = JobManager(lambda: settings)
        created.append(mgr)
        return mgr

    yield make
    for mgr in created:
        mgr.shutdown()


def ok_convert(result_path="/tmp/x.mp3"):
    from harvwave.convert import ConvertResult
    from pathlib import Path

    def impl(track_, settings, progress_cb=None, cancelled=None):
        if progress_cb:
            progress_cb("downloading", 0.5, "half")
            progress_cb("done", 1.0, "finished")
        return ConvertResult(track=track_, output_path=Path(result_path), size_bytes=1234)
    return impl


def test_jobs_run_and_report_done(manager):
    mgr = manager(ok_convert())
    ids = mgr.add([track(1), track(2)])
    assert len(ids) == 2
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    states = [j["state"] for j in mgr.snapshot()["jobs"]]
    assert states == ["done", "done"]
    assert mgr.snapshot()["jobs"][0]["size_bytes"] == 1234


def test_a_failing_conversion_is_reported_and_retryable(manager):
    from harvwave.convert import ConvertError

    attempts = []

    def flaky(track_, settings, progress_cb=None, cancelled=None):
        attempts.append(1)
        if len(attempts) == 1:
            raise ConvertError("source said no")
        return ok_convert()(track_, settings, progress_cb, cancelled)

    mgr = manager(flaky)
    job_id = mgr.add([track(1)])[0]
    assert wait_for(lambda: mgr.snapshot()["jobs"][0]["state"] == "error")
    assert mgr.snapshot()["jobs"][0]["error"] == "source said no"

    assert mgr.retry(job_id) is True
    assert wait_for(lambda: mgr.snapshot()["jobs"][0]["state"] == "done")
    assert len(attempts) == 2


def test_an_unexpected_exception_does_not_kill_the_worker(manager):
    def explode(track_, settings, progress_cb=None, cancelled=None):
        raise ValueError("something nobody predicted")

    mgr = manager(explode)
    mgr.add([track(1)])
    assert wait_for(lambda: mgr.snapshot()["jobs"][0]["state"] == "error")
    assert "Unexpected error" in mgr.snapshot()["jobs"][0]["error"]
    # the pool must still accept new work
    mgr._settings_provider().concurrency = 2
    mgr.add([track(2)])
    assert wait_for(lambda: len([j for j in mgr.snapshot()["jobs"] if j["state"] == "error"]) == 2)


def test_only_failed_jobs_can_be_retried(manager):
    mgr = manager(ok_convert())
    job_id = mgr.add([track(1)])[0]
    assert wait_for(lambda: mgr.snapshot()["jobs"][0]["state"] == "done")
    assert mgr.retry(job_id) is False
    assert mgr.retry("nonexistent") is False


def test_cancelling_a_queued_job_stops_it_before_it_starts(manager):
    gate = threading.Event()

    def slow(track_, settings, progress_cb=None, cancelled=None):
        gate.wait(5)
        return ok_convert()(track_, settings, progress_cb, cancelled)

    mgr = manager(slow)
    ids = mgr.add([track(i) for i in range(6)])
    # with concurrency 2, the later jobs are still queued
    assert mgr.cancel(ids[-1]) is True
    assert wait_for(lambda: next(j["state"] for j in mgr.snapshot()["jobs"] if j["id"] == ids[-1]) == "cancelled")
    gate.set()


def test_cancel_all_empties_the_queue(manager):
    gate = threading.Event()

    def slow(track_, settings, progress_cb=None, cancelled=None):
        for _ in range(100):
            if cancelled and cancelled():
                from harvwave.convert import ConvertError
                raise ConvertError("Cancelled")
            if gate.wait(0.05):
                break
        return ok_convert()(track_, settings, progress_cb, cancelled)

    mgr = manager(slow)
    mgr.add([track(i) for i in range(5)])
    time.sleep(0.2)
    mgr.cancel_all()
    assert wait_for(lambda: mgr.snapshot()["active"] == 0, timeout=12)
    gate.set()
    assert all(j["state"] in {"cancelled", "done"} for j in mgr.snapshot()["jobs"])


def test_cancelling_a_finished_job_does_nothing(manager):
    mgr = manager(ok_convert())
    job_id = mgr.add([track(1)])[0]
    assert wait_for(lambda: mgr.snapshot()["jobs"][0]["state"] == "done")
    assert mgr.cancel(job_id) is False


def test_clear_finished_keeps_running_jobs(manager):
    gate = threading.Event()
    started = threading.Event()

    def slow(track_, settings, progress_cb=None, cancelled=None):
        started.set()
        gate.wait(5)
        return ok_convert()(track_, settings, progress_cb, cancelled)

    mgr = manager(slow)
    mgr.add([track(1)])
    assert started.wait(5)
    assert mgr.clear_finished() == 0
    gate.set()
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    assert mgr.clear_finished() == 1
    assert mgr.snapshot()["jobs"] == []


def test_subscribers_receive_job_events(manager):
    mgr = manager(ok_convert())
    queue = mgr.subscribe()
    mgr.add([track(1)])
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    payloads = []
    while not queue.empty():
        payloads.append(queue.get_nowait())
    assert payloads, "no events were published"
    assert all(p["type"] == "job" for p in payloads)
    assert payloads[-1]["job"]["state"] == "done"
    mgr.unsubscribe(queue)


def test_a_stalled_subscriber_cannot_block_conversions(manager):
    mgr = manager(ok_convert())
    queue = mgr.subscribe()
    # Never drain it: the manager must drop old events instead of blocking.
    mgr.add([track(i) for i in range(40)])
    assert wait_for(lambda: mgr.snapshot()["active"] == 0, timeout=20)
    assert queue.full() or queue.qsize() > 0
    mgr.unsubscribe(queue)


def test_completed_paths_only_lists_successes(manager):
    from harvwave.convert import ConvertError
    from pathlib import Path

    def half(track_, settings, progress_cb=None, cancelled=None):
        if track_.id.endswith("2"):
            raise ConvertError("nope")
        from harvwave.convert import ConvertResult
        return ConvertResult(track=track_, output_path=Path(f"/tmp/{track_.id[-1]}.mp3"))

    mgr = manager(half)
    mgr.add([track(1), track(2), track(3)])
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    paths = [p.name for p in mgr.completed_paths()]
    assert paths == ["1.mp3", "3.mp3"]


def test_the_same_song_from_three_sources_is_converted_once(manager):
    mgr = manager(ok_convert())
    same = [
        Track(id="youtube:1", provider="youtube", title="Blue Monday (Official Video)",
              artist="New Order", url="https://example.invalid/1"),
        Track(id="applemusic:1", provider="applemusic", title="Blue Monday",
              artist="New Order", needs_resolve=True),
        Track(id="soundcloud:1", provider="soundcloud", title="Blue Monday",
              artist="New Order", url="https://example.invalid/3"),
    ]
    mgr.add(same)
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    states = [j["state"] for j in mgr.snapshot()["jobs"]]
    assert states.count("done") == 1
    assert states.count("skipped") == 2
    skipped = [j for j in mgr.snapshot()["jobs"] if j["state"] == "skipped"]
    assert "already queued from youtube" in skipped[0]["detail"]


def test_youtube_style_artist_prefix_is_matched_against_a_catalogue_hit(manager):
    mgr = manager(ok_convert())
    mgr.add([
        Track(id="youtube:1", provider="youtube", title="New Order - Blue Monday",
              artist="New Order", url="https://example.invalid/1"),
        Track(id="applemusic:1", provider="applemusic", title="Blue Monday",
              artist="New Order", needs_resolve=True),
    ])
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    assert [j["state"] for j in mgr.snapshot()["jobs"]] == ["done", "skipped"]


def test_different_songs_by_one_artist_are_all_converted(manager):
    mgr = manager(ok_convert())
    mgr.add([
        Track(id="youtube:1", provider="youtube", title="Blue Monday", artist="New Order",
              url="https://example.invalid/1"),
        Track(id="youtube:2", provider="youtube", title="Temptation", artist="New Order",
              url="https://example.invalid/2"),
        Track(id="youtube:3", provider="youtube", title="Blue Monday (Hardfloor Remix)",
              artist="New Order", url="https://example.invalid/3"),
    ])
    assert wait_for(lambda: mgr.snapshot()["active"] == 0)
    assert [j["state"] for j in mgr.snapshot()["jobs"]] == ["done", "done", "done"]


def test_a_failed_job_does_not_block_requeueing_the_same_song(manager):
    from harvwave.convert import ConvertError

    calls = []

    def fail_first(track_, settings, progress_cb=None, cancelled=None):
        calls.append(track_.id)
        if len(calls) == 1:
            raise ConvertError("source said no")
        return ok_convert()(track_, settings, progress_cb, cancelled)

    mgr = manager(fail_first)
    mgr.add([Track(id="youtube:1", provider="youtube", title="Blue Monday",
                   artist="New Order", url="https://example.invalid/1")])
    assert wait_for(lambda: mgr.snapshot()["jobs"][0]["state"] == "error")
    # a second source for the same song must be allowed through now
    mgr.add([Track(id="soundcloud:1", provider="soundcloud", title="Blue Monday",
                   artist="New Order", url="https://example.invalid/2")])
    assert wait_for(lambda: mgr.snapshot()["jobs"][1]["state"] == "done")
