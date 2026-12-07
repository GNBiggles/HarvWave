"""The endpoints the UI's buttons reach that the first API tests did not cover."""
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, audio_fixtures):
    import harvwave.config as config
    import harvwave.convert as convert
    import harvwave.server as server
    from harvwave.jobs import JobManager

    server._settings = config.Settings(
        output_dir=str(tmp_path / "out"), embed_artwork=False,
        skip_existing=False, concurrency=1,
    )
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


# ----------------------------------------------------------------- browse

def test_browse_lists_folders_only(client, tmp_path):
    """The folder picker must never expose file contents, or even filenames."""
    root = tmp_path / "walk"
    (root / "Albums").mkdir(parents=True)
    (root / ".hidden").mkdir()
    (root / "secrets.txt").write_text("not for the browser")

    body = client.get("/api/browse", params={"path": str(root)}).json()
    names = [f["name"] for f in body["folders"]]
    assert names == ["Albums"]
    assert "secrets.txt" not in str(body)
    assert body["path"] == str(root.resolve())
    assert body["parent"] == str(root.parent)


def test_browse_rejects_a_file(client, tmp_path):
    target = tmp_path / "song.mp3"
    target.write_bytes(b"")
    response = client.get("/api/browse", params={"path": str(target)})
    assert response.status_code == 400
    assert "not a folder" in response.json()["detail"]


def test_browse_reports_whether_it_can_be_written_to(client, tmp_path):
    body = client.get("/api/browse", params={"path": str(tmp_path)}).json()
    assert body["writable"] is True


# ----------------------------------------------------------------- expand

def test_expand_turns_an_album_into_tracks(client, monkeypatch):
    from harvwave.sources import apple
    from harvwave.sources.base import Track

    monkeypatch.setattr(apple, "album_tracks", lambda album_id, country: [
        Track(id="applemusic:1", provider="applemusic", title="Blue Monday",
              artist="New Order", duration=449.0, needs_resolve=True),
        Track(id="applemusic:2", provider="applemusic", title="Temptation",
              artist="New Order", duration=415.0, needs_resolve=True),
    ])
    body = client.post("/api/expand", json={"kind": "album", "id": "123"}).json()
    assert [t["title"] for t in body["results"]] == ["Blue Monday", "Temptation"]
    assert body["results"][0]["duration_label"] == "7:29"


def test_expand_refuses_a_kind_it_does_not_know(client):
    response = client.post("/api/expand", json={"kind": "playlist", "id": "1"})
    assert response.status_code == 400


def test_expand_says_so_when_the_catalogue_is_empty(client, monkeypatch):
    from harvwave.sources import apple
    monkeypatch.setattr(apple, "album_tracks", lambda album_id, country: [])
    response = client.post("/api/expand", json={"kind": "album", "id": "123"})
    assert response.status_code == 404


# ---------------------------------------------------------------- library

def test_library_endpoints_report_what_was_converted(client, tmp_path):
    import harvwave.library as library
    song = tmp_path / "bm.mp3"
    song.write_bytes(b"x" * 4096)
    library.remember("youtube:abc", song, title="Blue Monday", artist="New Order")

    assert client.get("/api/library").json()["converted"] == 1
    recent = client.get("/api/library/recent").json()["tracks"]
    assert recent[0]["title"] == "Blue Monday"
    listing = client.get("/api/library/tracks").json()
    assert listing["count"] == 1
    assert listing["total_bytes"] == 4096


def test_the_library_forgets_a_track_whose_file_has_gone(client, tmp_path):
    """Deleting the MP3 in a file manager must not leave a ghost row."""
    import harvwave.library as library
    song = tmp_path / "bm.mp3"
    song.write_bytes(b"x")
    library.remember("youtube:abc", song, title="Blue Monday")
    song.unlink()
    assert client.get("/api/library/tracks").json()["count"] == 0


def test_library_tracks_can_be_filtered(client, tmp_path):
    import harvwave.library as library
    for key, title in (("a", "Blue Monday"), ("b", "Temptation")):
        song = tmp_path / f"{key}.mp3"
        song.write_bytes(b"x")
        library.remember(key, song, title=title, artist="New Order")
    found = client.get("/api/library/tracks", params={"q": "tempt"}).json()
    assert [t["title"] for t in found["tracks"]] == ["Temptation"]


def test_forgetting_a_track_leaves_the_file_alone(client, tmp_path):
    import harvwave.library as library
    song = tmp_path / "bm.mp3"
    song.write_bytes(b"id3")
    library.remember("youtube:abc", song, title="Blue Monday")

    body = client.request("DELETE", "/api/library/entry", params={"key": "youtube:abc"}).json()
    assert body["file_deleted"] is False
    assert song.exists(), "removing a library entry must not touch the recording"
    assert library.lookup("youtube:abc") is None


def test_deleting_a_track_removes_the_file_too(client, tmp_path):
    import harvwave.library as library
    song = tmp_path / "bm.mp3"
    song.write_bytes(b"id3")
    library.remember("youtube:abc", song, title="Blue Monday")

    body = client.request("DELETE", "/api/library/entry",
                          params={"key": "youtube:abc", "delete_file": "true"}).json()
    assert body["file_deleted"] is True
    assert not song.exists()


def test_forgetting_a_track_that_was_never_there(client):
    response = client.request("DELETE", "/api/library/entry", params={"key": "nope"})
    assert response.status_code == 404


# ------------------------------------------------------- convert a folder

def test_converting_a_folder_queues_its_audio(client, tmp_path, audio_fixtures):
    folder = tmp_path / "rips"
    (folder / "deep").mkdir(parents=True)
    shutil.copy2(audio_fixtures["flac"], folder / "one.flac")
    shutil.copy2(audio_fixtures["mp3_320"], folder / "deep" / "two.mp3")
    (folder / "notes.txt").write_text("not audio")

    body = client.post("/api/convert/folder", json={"path": str(folder)}).json()
    assert body["queued"] == 2


def test_converting_a_folder_can_stay_on_the_top_level(client, tmp_path, audio_fixtures):
    folder = tmp_path / "rips"
    (folder / "deep").mkdir(parents=True)
    shutil.copy2(audio_fixtures["flac"], folder / "one.flac")
    shutil.copy2(audio_fixtures["flac"], folder / "deep" / "two.flac")

    body = client.post("/api/convert/folder",
                       json={"path": str(folder), "recursive": False}).json()
    assert body["queued"] == 1


def test_converting_an_empty_folder_says_so(client, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    response = client.post("/api/convert/folder", json={"path": str(empty)})
    assert response.status_code == 400
    assert "No audio files" in response.json()["detail"]


def test_converting_a_folder_that_is_not_there(client, tmp_path):
    response = client.post("/api/convert/folder", json={"path": str(tmp_path / "ghost")})
    assert response.status_code == 400


# -------------------------------------------------------- dropped uploads

def test_dropped_files_are_queued(client, audio_fixtures):
    response = client.post("/api/convert/files", files=[
        ("files", ("song.flac", audio_fixtures["flac"].read_bytes(), "audio/flac")),
    ])
    body = response.json()
    assert body["queued"] == 1
    assert body["rejected"] == []


def test_a_dropped_non_audio_file_is_named_not_converted(client, audio_fixtures):
    body = client.post("/api/convert/files", files=[
        ("files", ("song.flac", audio_fixtures["flac"].read_bytes(), "audio/flac")),
        ("files", ("notes.txt", b"not audio", "text/plain")),
    ]).json()
    assert body["queued"] == 1
    assert body["rejected"] == ["notes.txt"]


def test_dropping_nothing_usable_is_an_error(client):
    response = client.post("/api/convert/files", files=[
        ("files", ("notes.txt", b"not audio", "text/plain")),
    ])
    assert response.status_code == 400


def test_an_upload_cannot_write_outside_the_staging_folder(client, audio_fixtures):
    """A filename is attacker-controlled, so the path in it must be ignored."""
    body = client.post("/api/convert/files", files=[
        ("files", ("../../escape.flac", audio_fixtures["flac"].read_bytes(), "audio/flac")),
    ]).json()
    assert body["queued"] == 1
    assert not Path("/tmp/escape.flac").exists()


# ------------------------------------------------------------- the queue

def test_cancel_all_empties_the_queue(client):
    sample = {"id": "youtube:abc", "provider": "youtube", "title": "Blue Monday",
              "artist": "New Order", "url": "https://example.invalid/a"}
    client.post("/api/queue", json={"tracks": [sample]})
    assert client.post("/api/jobs/cancel-all").status_code == 200
    states = {j["state"] for j in client.get("/api/jobs").json()["jobs"]}
    assert states <= {"cancelled", "done", "running"}


def test_usb_drives_can_always_be_asked_for(client):
    """No stick plugged in is an empty list, not an error."""
    body = client.get("/api/usb/drives").json()
    assert isinstance(body["drives"], list)


# --------------------------------------------------------- open the folder

def test_open_folder_asks_the_shell_on_windows(client, tmp_path, monkeypatch):
    """Starting explorer as a child gave the desktop build a console window
    that flashed up and vanished. The shell's own open starts no process of
    ours, so there is nothing to flash."""
    import harvwave.server as server
    opened, started = [], []
    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    monkeypatch.setattr(server.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(server.processes, "popen", lambda cmd, **kw: started.append(cmd))

    body = client.post("/api/open-folder", json={"path": str(tmp_path)}).json()
    assert body["opened"] == str(tmp_path)
    assert opened == [str(tmp_path)]
    assert not started


def test_open_folder_launches_the_file_manager(client, tmp_path, monkeypatch):
    import harvwave.server as server
    calls = []
    monkeypatch.setattr(server.platform, "system", lambda: "Linux")
    monkeypatch.setattr(server.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(server.processes, "popen", lambda cmd, **kw: calls.append(cmd))

    body = client.post("/api/open-folder", json={"path": str(tmp_path)}).json()
    assert body["opened"] == str(tmp_path)
    assert calls and calls[0] == ["xdg-open", str(tmp_path)]


def test_open_folder_will_not_invent_a_folder(client, tmp_path):
    response = client.post("/api/open-folder", json={"path": str(tmp_path / "ghost")})
    assert response.status_code == 404


def test_open_folder_says_so_when_there_is_no_file_manager(client, tmp_path, monkeypatch):
    import harvwave.server as server
    monkeypatch.setattr(server.platform, "system", lambda: "Linux")
    monkeypatch.setattr(server.shutil, "which", lambda name: None)
    response = client.post("/api/open-folder", json={"path": str(tmp_path)})
    assert response.status_code == 501


# ------------------------------------------------------------ live updates

def test_the_event_stream_opens_with_a_snapshot_then_keeps_alive(client, monkeypatch):
    """The UI's progress comes down this stream.

    It must start with the current state, and it must keep sending something
    while nothing happens - a stream that goes quiet gets closed by proxies
    and browsers, and the progress ring then silently stops moving.
    """
    import json
    import harvwave.server as server

    # The real heartbeat is 15s, which this test has no reason to sit through.
    real_stream = server.jobs.stream
    monkeypatch.setattr(server.jobs, "stream", lambda heartbeat=0.2: real_stream(heartbeat))

    kinds = []
    with client.stream("GET", "/api/events") as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        for line in stream.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = json.loads(line[len("data: "):])
            kinds.append(payload["type"])
            if payload["type"] == "snapshot":
                assert "jobs" in payload
            if len(kinds) == 2:
                break
    assert kinds == ["snapshot", "ping"]
# ------------------------------------------------- playing before converting

def test_play_hands_back_a_token_url_and_not_the_real_one(client, monkeypatch):
    """The resolved URL expires and is tied to this machine, so the page gets
    a token instead - which also stops this endpoint becoming a way to make
    the machine fetch anything at all."""
    import harvwave.server as server

    captured = {}

    def fake_resolve(track):
        captured["url"] = track.url
        return "tok123", server.stream.Playable(
            url="https://cdn.example.test/secret-signed-url",
            mime="audio/mp4", duration=204.0,
        )

    monkeypatch.setattr(server.stream, "resolve", fake_resolve)
    body = client.post("/api/play", json={"track": {
        "id": "youtube:abc", "provider": "youtube", "title": "Blue Monday",
        "url": "https://www.youtube.com/watch?v=abc",
    }}).json()

    assert body["url"] == "/api/play/tok123"
    assert body["mime"] == "audio/mp4"
    assert body["duration"] == 204.0
    assert captured["url"] == "https://www.youtube.com/watch?v=abc"
    assert "secret-signed-url" not in str(body)


def test_play_resolves_a_catalogue_hit_to_the_copy_that_would_be_fetched(client, monkeypatch):
    """Hearing one upload and converting another would defeat the point."""
    import harvwave.server as server
    from harvwave.sources.base import Track

    def fake_find(track, **kw):
        return Track(id=track.id, provider="youtube", title=track.title,
                     url="https://www.youtube.com/watch?v=found", needs_resolve=False,
                     resolved_from="youtube:the same song")

    seen = {}

    def fake_resolve(track):
        seen["url"] = track.url
        return "tok", server.stream.Playable(url="https://cdn.example.test/x")

    monkeypatch.setattr(server, "resolve_audio_source", fake_find)
    monkeypatch.setattr(server.stream, "resolve", fake_resolve)

    body = client.post("/api/play", json={"track": {
        "id": "applemusic:1", "provider": "applemusic", "title": "Blue Monday",
        "needs_resolve": True,
    }}).json()

    assert seen["url"] == "https://www.youtube.com/watch?v=found"
    assert body["source"] == "youtube:the same song"


def test_play_says_so_when_there_is_no_copy_to_be_found(client, monkeypatch):
    import harvwave.server as server
    from harvwave.convert import ConvertError

    def no_luck(track, **kw):
        raise ConvertError("Could not find an openly streamable copy.")

    monkeypatch.setattr(server, "resolve_audio_source", no_luck)
    response = client.post("/api/play", json={"track": {
        "id": "applemusic:1", "provider": "applemusic", "title": "Obscure",
        "needs_resolve": True,
    }})
    assert response.status_code == 404
    assert "streamable" in response.json()["detail"]


def test_streaming_an_expired_token_asks_for_another_press(client):
    response = client.get("/api/play/nothing-by-that-name")
    assert response.status_code == 404
    assert "press play again" in response.json()["detail"]
