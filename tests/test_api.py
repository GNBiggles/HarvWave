"""The HTTP surface the UI talks to."""
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, audio_fixtures):
    import harvwave.config as config
    import harvwave.convert as convert
    import harvwave.server as server

    server._settings = config.Settings(
        output_dir=str(tmp_path / "out"), embed_artwork=False, skip_existing=False, concurrency=2,
    )
    # The server keeps one process-wide queue; give each test its own so jobs
    # from an earlier test cannot leak into this one.
    from harvwave.jobs import JobManager
    monkeypatch.setattr(server, "jobs", JobManager(server.get_settings))

    def fake_download(track, dest, settings, progress_cb=convert._noop):
        target = Path(dest) / "stub.opus"
        shutil.copy2(audio_fixtures["opus"], target)
        progress_cb("downloading", 1.0, "stub")
        return target, {"id": "stub", "title": track.title}

    monkeypatch.setattr(convert, "download_audio", fake_download)
    with TestClient(server.app) as test_client:
        yield test_client
        # Jobs run on their own threads. Stop them before pytest removes the
        # folders they are converting into, or the teardown races the worker.
        server.jobs.cancel_all()


SAMPLE = {"id": "youtube:abc", "provider": "youtube", "title": "Blue Monday",
          "artist": "New Order", "url": "https://example.invalid/watch?v=abc"}


def test_health_reports_the_tooling(client):
    body = client.get("/api/health").json()
    assert body["app"] == "HarvWave"
    assert body["ffmpeg"] is True and body["ffprobe"] is True
    assert body["output_writable"] is True


def test_profiles_and_providers_are_listed_for_the_ui(client):
    body = client.get("/api/profiles").json()
    assert {p["key"] for p in body["profiles"]} == {"transparent", "mp3_320", "mp3_v2", "original"}
    assert {p["key"] for p in body["providers"]} == {"youtube", "soundcloud", "applemusic"}
    assert "flat" in body["layouts"]


def test_settings_round_trip(client):
    assert client.get("/api/settings").json()["profile"] == "transparent"
    saved = client.put("/api/settings", json={"profile": "mp3_320", "concurrency": 4}).json()
    assert saved["settings"]["profile"] == "mp3_320"
    assert client.get("/api/settings").json()["concurrency"] == 4


def test_settings_reject_nonsense(client):
    assert client.put("/api/settings", json={"profile": "lossless-unicorn"}).status_code == 400
    assert client.put("/api/settings", json={"providers": ["spotify"]}).status_code == 400
    assert client.put("/api/settings", json={"usb_layout": "sideways"}).status_code == 400


def test_concurrency_is_clamped_to_something_sources_tolerate(client):
    assert client.put("/api/settings", json={"concurrency": 99}).json()["settings"]["concurrency"] == 8
    assert client.put("/api/settings", json={"concurrency": 0}).json()["settings"]["concurrency"] == 1


def test_queueing_runs_the_conversion(client):
    response = client.post("/api/queue", json={"tracks": [SAMPLE]})
    assert response.status_code == 200
    assert response.json()["queued"] == 1

    for _ in range(100):
        jobs = client.get("/api/jobs").json()["jobs"]
        if jobs and jobs[0]["state"] in {"done", "error", "skipped"}:
            break
        time.sleep(0.1)
    job = client.get("/api/jobs").json()["jobs"][0]
    assert job["state"] == "done", job.get("error")
    assert job["output_name"].endswith(".mp3")
    assert Path(job["output_path"]).is_file()
    assert "Re-encoded" in job["quality_note"]


def test_queueing_rubbish_is_rejected(client):
    assert client.post("/api/queue", json={"tracks": []}).status_code == 400
    assert client.post("/api/queue", json={"tracks": [{"title": "no id"}]}).status_code == 400


def test_unknown_track_fields_are_ignored_rather_than_crashing(client):
    payload = dict(SAMPLE, duration_label="3:21", display_artist="New Order", nonsense=True)
    assert client.post("/api/queue", json={"tracks": [payload]}).status_code == 200


def test_clearing_and_cancelling(client):
    client.post("/api/queue", json={"tracks": [SAMPLE]})
    for _ in range(100):
        if client.get("/api/jobs").json()["active"] == 0:
            break
        time.sleep(0.1)
    assert client.post("/api/jobs/clear").json()["cleared"] >= 1
    assert client.get("/api/jobs").json()["jobs"] == []
    assert client.post("/api/jobs/does-not-exist/cancel").status_code == 404
    assert client.post("/api/jobs/does-not-exist/retry").status_code == 400


def test_usb_export_through_the_api(client, tmp_path):
    client.post("/api/queue", json={"tracks": [SAMPLE]})
    for _ in range(100):
        if client.get("/api/jobs").json()["active"] == 0:
            break
        time.sleep(0.1)
    stick = tmp_path / "USB"
    stick.mkdir()
    body = client.post("/api/usb/export", json={"target": str(stick)}).json()
    assert body["copied"] == 1
    assert list((stick / "Music").glob("*.mp3"))


def test_usb_export_with_nothing_converted_is_a_clear_400(client, tmp_path):
    stick = tmp_path / "USB"
    stick.mkdir()
    response = client.post("/api/usb/export", json={"target": str(stick)})
    assert response.status_code == 400
    assert "Nothing converted" in response.json()["detail"]


def test_usb_export_to_a_missing_drive(client):
    response = client.post("/api/usb/export", json={"target": "/definitely/not/mounted"})
    assert response.status_code == 400


def test_search_errors_are_surfaced_not_swallowed(client, monkeypatch):
    from harvwave.sources import PROVIDERS, SearchError

    def boom(query, limit):
        raise SearchError("youtube is unreachable")

    monkeypatch.setitem(PROVIDERS["youtube"], "search", boom)
    body = client.post("/api/search", json={"query": "blue monday", "providers": ["youtube"]}).json()
    assert body["results"] == []
    assert body["errors"][0]["error"] == "youtube is unreachable"


def test_search_interleaves_providers_so_one_source_cannot_dominate(client, monkeypatch):
    from harvwave.sources import PROVIDERS
    from harvwave.sources.base import Track

    def fake(provider):
        def search(query, limit):
            return [Track(id=f"{provider}:{i}", provider=provider, title=f"{provider} {i}")
                    for i in range(3)]
        return search

    for name in ("youtube", "soundcloud"):
        monkeypatch.setitem(PROVIDERS[name], "search", fake(name))
    results = client.post("/api/search", json={
        "query": "x", "providers": ["youtube", "soundcloud"]}).json()["results"]
    assert [r["provider"] for r in results[:4]] == ["youtube", "soundcloud", "youtube", "soundcloud"]


def test_search_with_no_providers_is_rejected(client):
    assert client.post("/api/search", json={"query": "x", "providers": []}).status_code == 400


def test_the_ui_is_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "HarvWave" in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/styles.css").status_code == 200
    assert client.get("/favicon.svg").status_code == 200
