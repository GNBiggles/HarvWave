"""The local HarvWave server: JSON API plus the single-page UI.

Binds to 127.0.0.1 by default. Nothing is uploaded anywhere - searches go
straight from this machine to the source, and the files stay on this machine.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
import platform
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields as dataclass_fields
from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, config, library, localfiles, processes, stream, usb
from .convert import ConvertError, resolve_audio_source
from .collapse import collapse
from .jobs import JobManager
from .quality import PROFILES, human_duration, tool_available
from .sources import DEFAULT_PROVIDERS, PROVIDERS, SearchError
from .sources import apple, ytdlp_search
from .sources.base import Track

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"

_settings = config.load()


def get_settings() -> config.Settings:
    return _settings


jobs = JobManager(get_settings)
app = FastAPI(title="HarvWave", version=__version__, docs_url=None, redoc_url=None)


# --------------------------------------------------------------------------- #
# request models
# --------------------------------------------------------------------------- #

class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=400)
    providers: list[str] | None = None
    limit: int | None = None
    # all | tracks | albums | artists - the tabs above the results
    tab: str = "all"


class ExpandRequest(BaseModel):
    kind: str  # album | artist
    id: str


class PlayRequest(BaseModel):
    track: dict


class QueueRequest(BaseModel):
    tracks: list[dict] = Field(default_factory=list)


class ExportRequest(BaseModel):
    target: str
    layout: str = "flat"
    number_prefix: bool = True
    write_playlist: bool = True
    subfolder: str = "Music"
    ascii_only: bool = True
    files: list[str] | None = None


_TRACK_FIELDS = {f.name for f in dataclass_fields(Track)}


def track_from_dict(data: dict) -> Track:
    clean = {k: v for k, v in (data or {}).items() if k in _TRACK_FIELDS}
    if not clean.get("id") or not clean.get("provider") or not clean.get("title"):
        raise HTTPException(400, "A queued track needs at least id, provider and title.")
    clean.setdefault("extra", {})
    if not isinstance(clean["extra"], dict):
        clean["extra"] = {}
    return Track(**clean)


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

@app.get("/api/health")
def health() -> dict:
    import yt_dlp

    out_dir = Path(get_settings().output_dir).expanduser()
    return {
        "app": "HarvWave",
        "version": __version__,
        "ffmpeg": tool_available("ffmpeg"),
        "ffprobe": tool_available("ffprobe"),
        "yt_dlp": yt_dlp.version.__version__,
        "python": platform.python_version(),
        "platform": platform.system(),
        "output_dir": str(out_dir),
        "output_writable": _writable(out_dir),
        "library_count": library.count(),
    }


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".harvwave-write-test"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


@app.get("/api/profiles")
def profiles() -> dict:
    return {
        "profiles": [
            {"key": p.key, "label": p.label, "description": p.description, "container": p.container}
            for p in PROFILES.values()
        ],
        "providers": [{"key": k, "label": v["label"], "note": v["note"]} for k, v in PROVIDERS.items()],
        "layouts": usb.LAYOUTS,
    }


@app.get("/api/settings")
def read_settings() -> dict:
    return get_settings().to_dict()


@app.put("/api/settings")
def write_settings(updates: dict = Body(...)) -> dict:
    global _settings
    candidate = _settings.merged(updates)
    if candidate.profile not in PROFILES:
        raise HTTPException(400, f"Unknown profile {candidate.profile!r}")
    if candidate.usb_layout not in usb.LAYOUTS:
        raise HTTPException(400, f"Unknown USB layout {candidate.usb_layout!r}")
    bad = [p for p in candidate.providers if p not in PROVIDERS]
    if bad:
        raise HTTPException(400, f"Unknown provider(s): {', '.join(bad)}")
    candidate.concurrency = max(1, min(int(candidate.concurrency), 8))
    candidate.search_limit = max(5, min(int(candidate.search_limit), 50))

    _settings = candidate
    config.save(_settings)
    out_dir = Path(_settings.output_dir).expanduser()
    return {
        "settings": _settings.to_dict(),
        "output_writable": _writable(out_dir),
        "output_dir": str(out_dir),
    }


@app.post("/api/search")
def search(req: SearchRequest) -> dict:
    settings = get_settings()
    # An omitted list means "use my saved sources"; an explicitly empty list is
    # a mistake worth reporting rather than quietly searching everything.
    requested = req.providers if req.providers is not None else (settings.providers or DEFAULT_PROVIDERS)
    providers = [p for p in requested if p in PROVIDERS]
    if not providers:
        raise HTTPException(400, "No usable providers selected.")
    limit = req.limit or settings.search_limit
    query = req.query.strip()

    # A pasted link is not a search: expand it into its tracks instead.
    if query.startswith(("http://", "https://")):
        return _expand_link(query)

    # Albums and artists are catalogue concepts, so they come from Apple's
    # catalogue; picking one expands it into tracks that can be queued.
    if req.tab in ("albums", "artists"):
        finder = apple.search_albums if req.tab == "albums" else apple.search_artists
        try:
            items = finder(query, limit, settings.apple_country)
        except SearchError as exc:
            return {"query": query, "tab": req.tab, "results": [],
                    "errors": [{"provider": "applemusic", "error": str(exc)}], "counts": {}}
        return {"query": query, "tab": req.tab, "collections": items,
                "results": [], "errors": [], "counts": {req.tab: len(items)}}

    results: dict[str, list[Track]] = {}
    errors: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        futures = {
            pool.submit(PROVIDERS[name]["search"], query, limit): name
            for name in providers
        }
        for future, name in futures.items():
            try:
                results[name] = future.result(timeout=90)
            except SearchError as exc:
                errors.append({"provider": name, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                errors.append({"provider": name, "error": f"{name} search failed: {exc}"})

    # Interleave so the first screen shows every provider, not 20 of one.
    interleaved: list[Track] = []
    for index in range(limit):
        for name in providers:
            bucket = results.get(name) or []
            if index < len(bucket):
                interleaved.append(bucket[index])

    # The same song from three sources is three identical-looking rows and
    # one real choice, so fold them into one and pick the source here.
    interleaved = collapse(interleaved, query_text=query)

    # The All tab also shows a few matching albums, so "I want that whole
    # record" is one click rather than twelve searches.
    collections: list[dict] = []
    if req.tab == "all" and "applemusic" in providers:
        try:
            collections = apple.search_albums(query, 6, settings.apple_country)
        except SearchError:
            collections = []

    return {
        "query": query,
        "tab": req.tab,
        "results": [_track_payload(t) for t in interleaved],
        "collections": collections,
        "errors": errors,
        "counts": {name: len(v) for name, v in results.items()},
    }


@app.post("/api/expand")
def expand_collection(req: ExpandRequest) -> dict:
    """Turn an album or artist from the catalogue into queueable tracks."""
    country = get_settings().apple_country
    try:
        if req.kind == "album":
            tracks = apple.album_tracks(req.id, country)
        elif req.kind == "artist":
            tracks = apple.artist_tracks(req.id, 50, country)
        else:
            raise HTTPException(400, f"Cannot expand {req.kind!r}.")
    except SearchError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not tracks:
        raise HTTPException(404, "Apple's catalogue returned no songs for that.")
    return {"results": [_track_payload(t) for t in tracks]}


def _expand_link(url: str) -> dict:
    try:
        tracks = apple.expand_apple_url(url) if "music.apple.com" in url else ytdlp_search.expand_url(url)
    except SearchError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "query": url,
        "link": True,
        "results": [_track_payload(t) for t in tracks],
        "errors": [],
        "counts": {"link": len(tracks)},
    }


def _track_payload(track: Track) -> dict:
    data = track.to_dict()
    data["duration_label"] = human_duration(track.duration)
    data["display_artist"] = track.display_artist
    return data


# --------------------------------------------------------------- listening

@app.post("/api/play")
def start_playing(req: PlayRequest) -> dict:
    """Point the page at the whole song, without queueing or keeping anything.

    Thirty seconds is not enough to tell the right version of a song from the
    wrong one, so this plays the same upload the converter would fetch. The
    bytes pass through and are never written down.
    """
    track = track_from_dict(req.track)

    # A catalogue hit carries no audio URL, so find the upload the converter
    # would have settled on - the point is to hear the copy that would arrive.
    if track.needs_resolve or not track.url:
        try:
            track = resolve_audio_source(track)
        except ConvertError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.info("could not resolve %s for playing: %s", track.title, exc)
            raise HTTPException(502, "Could not find a copy to play.") from exc

    try:
        token, playable = stream.resolve(track)
    except stream.StreamError as exc:
        raise HTTPException(502, str(exc)) from exc

    return {
        "url": f"/api/play/{token}",
        "mime": playable.mime,
        "duration": playable.duration,
        "source": track.resolved_from or track.provider,
    }


@app.get("/api/play/{token}")
def play(token: str, request: Request) -> StreamingResponse:
    """Hand on the audio for a token from /api/play, ranges included."""
    playable = stream.lookup(token)
    if playable is None:
        # The URL behind it expires; pressing play again resolves a new one.
        raise HTTPException(404, "That is no longer playable - press play again.")

    try:
        upstream = stream.open_upstream(playable, request.headers.get("range", ""))
    except stream.StreamError as exc:
        raise HTTPException(502, str(exc)) from exc

    # Accept-Ranges and whatever the host said about length are what let the
    # player draw a timeline and seek within the song.
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    for name in ("Content-Range", "Content-Length"):
        value = upstream.headers.get(name)
        if value:
            headers[name] = value

    return StreamingResponse(
        stream.body(upstream),
        status_code=upstream.status_code,
        media_type=playable.mime,
        headers=headers,
    )


@app.post("/api/queue")
def enqueue(req: QueueRequest) -> dict:
    if not req.tracks:
        raise HTTPException(400, "Nothing to queue.")
    tracks = [track_from_dict(t) for t in req.tracks]
    ids = jobs.add(tracks)
    return {"queued": len(ids), "ids": ids, **jobs.snapshot()}


@app.get("/api/jobs")
def list_jobs() -> dict:
    return jobs.snapshot()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    if not jobs.cancel(job_id):
        raise HTTPException(404, "That job is not running.")
    return jobs.snapshot()


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str) -> dict:
    if not jobs.retry(job_id):
        raise HTTPException(400, "Only failed or cancelled jobs can be retried.")
    return jobs.snapshot()


@app.post("/api/jobs/cancel-all")
def cancel_all() -> dict:
    return {"cancelled": jobs.cancel_all(), **jobs.snapshot()}


@app.post("/api/jobs/clear")
def clear_finished() -> dict:
    return {"cleared": jobs.clear_finished(), **jobs.snapshot()}


@app.get("/api/events")
def events() -> StreamingResponse:
    def generate():
        for payload in jobs.stream():
            yield f"data: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/usb/drives")
def usb_drives() -> dict:
    return {"drives": usb.list_removable_drives(), "layouts": usb.LAYOUTS}


@app.post("/api/usb/export")
def usb_export(req: ExportRequest) -> dict:
    files = [Path(f) for f in req.files] if req.files else jobs.completed_paths()
    if not files:
        raise HTTPException(400, "Nothing converted yet to copy across.")
    if req.layout not in usb.LAYOUTS:
        raise HTTPException(400, f"Unknown layout {req.layout!r}")
    try:
        result = usb.export(
            files, Path(req.target),
            layout=req.layout,
            number_prefix=req.number_prefix,
            write_playlist=req.write_playlist,
            subfolder=req.subfolder,
            ascii_only=req.ascii_only,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "copied": len(result.copied),
        "skipped": len(result.skipped),
        "failed": result.failed,
        "playlist": result.playlist,
        "bytes_copied": result.bytes_copied,
        "warnings": result.warnings,
        "target": result.target,
    }


@app.post("/api/open-folder")
def open_folder(payload: dict = Body(default={})) -> dict:
    """Open the output folder in the desktop's file manager."""
    target = Path(payload.get("path") or get_settings().output_dir).expanduser()
    if not target.exists():
        raise HTTPException(404, f"{target} does not exist yet.")
    system = platform.system()
    if system == "Windows":
        # The shell's own "open", rather than starting explorer ourselves: no
        # process of ours means no console window flashing up with it.
        try:
            os.startfile(str(target))
        except OSError as exc:
            raise HTTPException(500, f"Could not open the folder: {exc}") from exc
        return {"opened": str(target)}

    opener = {"Darwin": "open"}.get(system, "xdg-open")
    if not shutil.which(opener):
        raise HTTPException(501, "No file manager available on this machine.")
    try:
        processes.popen([opener, str(target)], start_new_session=True)
    except OSError as exc:
        raise HTTPException(500, f"Could not open the folder: {exc}") from exc
    return {"opened": str(target)}


@app.get("/api/browse")
def browse(path: str = "") -> dict:
    """List sub-folders, so the Browse button can walk the disk.

    Folders only - no file contents are ever read or returned, and the server
    is bound to localhost.
    """
    target = Path(path).expanduser() if path else Path.home()
    try:
        target = target.resolve()
    except OSError as exc:
        raise HTTPException(400, f"Cannot read {path}: {exc}") from exc
    if not target.is_dir():
        raise HTTPException(400, f"{target} is not a folder.")
    try:
        entries = sorted(
            (p for p in target.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=lambda p: p.name.lower(),
        )
    except PermissionError as exc:
        raise HTTPException(403, f"No permission to read {target}.") from exc
    except OSError as exc:
        raise HTTPException(400, f"Cannot read {target}: {exc}") from exc
    parent = str(target.parent) if target.parent != target else ""
    return {
        "path": str(target),
        "parent": parent,
        "writable": os.access(target, os.W_OK),
        "folders": [{"name": p.name, "path": str(p)} for p in entries[:500]],
        "home": str(Path.home()),
    }


# The folder chooser runs in a throwaway child process rather than in this
# thread: a GUI toolkit wants to own the thread it was started on, and a dialog
# that fell over would otherwise take the server down with it.
_PICKER_SCRIPT = r"""
import sys
try:
    import tkinter
    from tkinter import filedialog
except Exception:
    sys.exit(3)
title = sys.argv[1] if len(sys.argv) > 1 else "Choose a folder"
start = sys.argv[2] if len(sys.argv) > 2 else ""
root = tkinter.Tk()
root.withdraw()
# Without this the dialog can open behind the browser window that asked for it.
root.attributes("-topmost", True)
try:
    chosen = filedialog.askdirectory(title=title, initialdir=start or None, mustexist=False)
finally:
    root.destroy()
sys.stdout.write(chosen or "")
"""
_PICKER_TIMEOUT = 300  # The dialog is modal; give someone time to actually look.


def _picker_python() -> str:
    """pythonw on Windows, so no console window blinks up behind the dialog."""
    exe = Path(sys.executable)
    if os.name == "nt":
        windowed = exe.with_name("pythonw.exe")
        if windowed.exists():
            return str(windowed)
    return str(exe)


# A packaged desktop build has no Python to spawn - sys.executable is the app
# itself, and launching that would open a second HarvWave - so the window it
# runs in registers its own native chooser here instead.
_folder_picker = None


def set_folder_picker(picker) -> None:
    """Use `picker(title, start)` for Browse instead of spawning a dialog.

    It returns the chosen folder, or something falsy if the person cancelled.
    """
    global _folder_picker
    _folder_picker = picker


def _picked(chosen: str) -> dict:
    if not chosen:
        return {"available": True, "cancelled": True}
    target = Path(chosen).expanduser()
    return {
        "available": True,
        "cancelled": False,
        "path": str(target),
        "writable": os.access(target, os.W_OK) if target.is_dir() else False,
    }


@app.post("/api/pick-folder")
def pick_folder(payload: dict = Body(default={})) -> dict:
    """Open the desktop's own folder chooser and report what was picked.

    HarvWave runs on the machine it shows up on, so the real file manager is
    available and is what people expect from a Browse button. A browser cannot
    hand back a filesystem path, which is why this goes through the server.
    """
    title = str(payload.get("title") or "Choose a folder")[:120]
    start = str(payload.get("path") or "").strip()
    if not start:
        start = str(Path(get_settings().output_dir).expanduser())
    # An initial folder that has since been deleted makes some dialogs refuse
    # to open at all, so fall back to somewhere that certainly exists.
    if not Path(start).expanduser().is_dir():
        start = str(Path.home())

    if _folder_picker is not None:
        try:
            return _picked((_folder_picker(title, start) or "").strip())
        except Exception as exc:  # noqa: BLE001 - Browse must not take the app down
            log.debug("the window's own folder chooser failed: %s", exc)
            return {"available": False, "reason": "The folder chooser could not be opened."}

    try:
        done = processes.run(
            [_picker_python(), "-I", "-c", _PICKER_SCRIPT, title, start],
            capture_output=True, text=True, timeout=_PICKER_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "The folder chooser was left open too long.") from None
    except OSError as exc:
        return {"available": False, "reason": f"Could not start the folder chooser: {exc}"}

    if done.returncode == 3:
        # No GUI toolkit here (a trimmed Linux Python, typically); the caller
        # falls back to HarvWave's own folder list.
        return {"available": False, "reason": "No desktop folder chooser on this machine."}
    if done.returncode != 0:
        log.debug("folder chooser exited %s: %s", done.returncode, (done.stderr or "").strip()[:400])
        return {"available": False, "reason": "The folder chooser could not be opened."}

    return _picked((done.stdout or "").strip())

@app.delete("/api/library/entry")
def library_forget(key: str, delete_file: bool = False) -> dict:
    """Drop a track from the library record, and optionally from disk."""
    record = library.lookup(key)
    if record is None:
        raise HTTPException(404, "That track is not in the library.")
    removed = False
    if delete_file:
        try:
            Path(record["path"]).unlink(missing_ok=True)
            removed = True
        except OSError as exc:
            raise HTTPException(400, f"Could not delete the file: {exc}") from exc
    library.forget(key)
    return {"forgotten": key, "file_deleted": removed}


@app.post("/api/library/rescan")
def library_rescan(payload: dict = Body(default={})) -> dict:
    """Rebuild the Library listing from the MP3s actually in the output folder.

    Nothing is downloaded, converted, moved or deleted - this only reads tags
    and writes rows, so it is safe to run whenever the Library looks emptier
    than the folder it points at.
    """
    folder = Path(payload.get("path") or get_settings().output_dir).expanduser()
    try:
        result = library.rescan(folder)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, f"Could not read {folder}: {exc}") from exc
    result["count"] = library.count()
    return result


@app.get("/api/library")
def library_stats() -> dict:
    return {"converted": library.count()}


@app.get("/api/library/recent")
def library_recent(limit: int = 8) -> dict:
    return {"tracks": library.recent(limit)}


@app.get("/api/library/tracks")
def library_tracks(q: str = "", limit: int = 500) -> dict:
    tracks = library.all_tracks(q, limit)
    return {
        "tracks": tracks,
        "total_bytes": sum(t["size_bytes"] for t in tracks),
        "count": len(tracks),
    }


class FolderRequest(BaseModel):
    path: str
    recursive: bool = True


@app.post("/api/convert/folder")
def convert_folder(req: FolderRequest) -> dict:
    """Queue every audio file in a folder, converting them where they sit."""
    try:
        files = localfiles.scan_folder(Path(req.path), recursive=req.recursive)
    except NotADirectoryError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, f"Could not read that folder: {exc}") from exc
    if not files:
        raise HTTPException(400, "No audio files in that folder.")
    ids = jobs.add([localfiles.track_for_file(p) for p in files])
    return {"queued": len(ids), "ids": ids}


@app.post("/api/convert/files")
async def convert_files(files: list[UploadFile] = File(...)) -> dict:
    """Queue files dropped onto the Converter view.

    The browser hands over the bytes rather than a path, so each one is written
    to a scratch folder first and removed again once it has been converted.
    """
    if not files:
        raise HTTPException(400, "No files were sent.")
    staging = config.APP_DIR / f"upload-{uuid.uuid4().hex[:8]}"
    staging.mkdir(parents=True, exist_ok=True)

    tracks = []
    rejected = []
    for upload in files:
        name = Path(upload.filename or "audio").name
        if Path(name).suffix.lower() not in localfiles.AUDIO_SUFFIXES:
            rejected.append(name)
            await upload.close()
            continue
        destination = staging / name
        try:
            with destination.open("wb") as handle:
                while chunk := await upload.read(1024 * 1024):
                    handle.write(chunk)
        finally:
            await upload.close()
        tracks.append(localfiles.track_for_file(destination, delete_after=True))

    if not tracks:
        shutil.rmtree(staging, ignore_errors=True)
        raise HTTPException(400, "None of those were audio files.")
    ids = jobs.add(tracks)
    return {"queued": len(ids), "ids": ids, "rejected": rejected}


@app.exception_handler(SearchError)
def search_error_handler(_request, exc: SearchError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=502)


# --------------------------------------------------------------------------- #
# UI (registered last so /api/* always wins)
# --------------------------------------------------------------------------- #

@app.get("/favicon.svg", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB_DIR / "favicon.svg", media_type="image/svg+xml")


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
