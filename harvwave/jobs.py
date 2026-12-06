"""The conversion queue: worker threads, progress, cancellation, retries."""
from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from .config import Settings
from .convert import ConvertError, convert_track
from .matching import normalize
from .sources.base import Track

log = logging.getLogger(__name__)

QUEUED, RUNNING, DONE, ERROR, CANCELLED, SKIPPED = "queued", "running", "done", "error", "cancelled", "skipped"
TERMINAL = {DONE, ERROR, CANCELLED, SKIPPED}
_PROGRESS_THROTTLE_S = 0.2


@dataclass
class Job:
    id: str
    track: Track
    state: str = QUEUED
    stage: str = "queued"
    progress: float = 0.0
    detail: str = ""
    error: str = ""
    output_path: str = ""
    quality_note: str = ""
    source_description: str = ""
    resolved_from: str = ""
    size_bytes: int = 0
    warnings: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    _cancel: bool = field(default=False, repr=False)
    _last_emit: float = field(default=0.0, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "state": self.state,
            "stage": self.stage,
            "progress": round(self.progress, 4),
            "detail": self.detail,
            "error": self.error,
            "output_path": self.output_path,
            "output_name": Path(self.output_path).name if self.output_path else "",
            "quality_note": self.quality_note,
            "source_description": self.source_description,
            "resolved_from": self.resolved_from,
            "size_bytes": self.size_bytes,
            "warnings": self.warnings,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "track": {
                "id": self.track.id,
                "title": self.track.title,
                "artist": self.track.display_artist,
                "album": self.track.album,
                "provider": self.track.provider,
                "duration": self.track.duration,
                "thumbnail": self.track.thumbnail,
                "url": self.track.url,
            },
        }


def _recording_key(track: Track) -> str:
    """Identifies a recording across sources: artist plus title, noise removed."""
    artist = normalize(track.display_artist)
    title = normalize(track.title)
    if not title:
        return ""
    # YouTube titles are usually "Artist - Title"; strip the artist so they
    # line up with a catalogue hit that keeps the two fields apart.
    if artist and title.startswith(artist + " "):
        title = title[len(artist) + 1:].strip()
    return f"{artist}|{title}"


class JobManager:
    """Runs conversions on a small pool of threads.

    Worker count follows the user's concurrency setting: sources rate-limit
    aggressive clients, so the default is deliberately low.
    """

    def __init__(self, settings_provider: Callable[[], Settings]):
        self._settings_provider = settings_provider
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.RLock()
        self._subscribers: list[queue.Queue[dict]] = []
        self._workers: list[threading.Thread] = []
        self._stop = threading.Event()
        self._ensure_workers()

    # ---------------------------------------------------------------- workers
    def _ensure_workers(self) -> None:
        want = max(1, min(int(self._settings_provider().concurrency or 3), 8))
        with self._lock:
            alive = [w for w in self._workers if w.is_alive()]
            self._workers = alive
            for _ in range(want - len(alive)):
                thread = threading.Thread(target=self._worker, name="harvwave-worker", daemon=True)
                thread.start()
                self._workers.append(thread)

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._run_job(job_id)
            except Exception as exc:  # noqa: BLE001 - a worker must never die
                log.exception("worker crashed on %s: %s", job_id, exc)
            finally:
                self._queue.task_done()

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.state in TERMINAL:
                return
            if job._cancel:
                job.state, job.stage = CANCELLED, "cancelled"
                job.finished_at = time.time()
                self._publish(job)
                return
            job.state, job.stage, job.started_at = RUNNING, "starting", time.time()
            self._publish(job)

        settings = self._settings_provider()

        def progress(stage: str, fraction: float, detail: str) -> None:
            now = time.time()
            job.stage, job.progress, job.detail = stage, fraction, detail
            if now - job._last_emit >= _PROGRESS_THROTTLE_S or fraction >= 1.0:
                job._last_emit = now
                self._publish(job)

        try:
            result = convert_track(job.track, settings, progress_cb=progress, cancelled=lambda: job._cancel)
        except ConvertError as exc:
            job.state = CANCELLED if job._cancel else ERROR
            job.stage = "cancelled" if job._cancel else "failed"
            job.error = "" if job._cancel else str(exc)
            job.progress = 0.0
        except Exception as exc:  # noqa: BLE001
            log.exception("unexpected failure converting %s", job.track.title)
            job.state, job.stage, job.error = ERROR, "failed", f"Unexpected error: {exc}"
        else:
            job.state = SKIPPED if result.skipped else DONE
            job.stage = "skipped" if result.skipped else "done"
            job.progress = 1.0
            job.detail = result.skip_reason or result.quality_note
            job.output_path = str(result.output_path) if result.output_path else ""
            job.quality_note = result.quality_note
            job.source_description = result.source_description
            job.resolved_from = result.track.resolved_from
            job.size_bytes = result.size_bytes
            job.warnings = result.warnings
            job.track = result.track
        finally:
            job.finished_at = time.time()
            self._publish(job)

    # ------------------------------------------------------------------- api
    def add(self, tracks: list[Track]) -> list[str]:
        """Queue tracks, collapsing the same recording offered by several sources.

        Searching three sources at once means one song shows up three times, so
        a bulk selection would otherwise write the same track to the USB stick
        three times over. The duplicate is kept visible as a skipped row rather
        than silently dropped, and `retry` ignores this check so a deliberate
        second copy is still possible.
        """
        ids = []
        with self._lock:
            for track in tracks:
                job = Job(id=uuid.uuid4().hex[:12], track=track)
                self._jobs[job.id] = job
                self._order.append(job.id)
                ids.append(job.id)

                twin = self._find_twin(job)
                if twin is not None:
                    job.state, job.stage = SKIPPED, "duplicate"
                    job.detail = (
                        f"Same song already queued from {twin.track.provider}"
                        if twin.track.provider != track.provider
                        else "Same song already queued"
                    )
                    job.finished_at = time.time()
                    job.progress = 1.0
                    self._publish(job)
                    continue

                self._queue.put(job.id)
                self._publish(job)
        self._ensure_workers()
        return ids

    def _find_twin(self, job: Job) -> Job | None:
        key = _recording_key(job.track)
        if not key:
            return None
        for existing_id in self._order:
            existing = self._jobs.get(existing_id)
            if existing is None or existing.id == job.id:
                continue
            if existing.state in {ERROR, CANCELLED}:
                continue
            if _recording_key(existing.track) == key:
                return existing
        return None

    def retry(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.state not in {ERROR, CANCELLED}:
                return False
            job.state, job.stage, job.error, job.progress = QUEUED, "queued", "", 0.0
            job.detail, job._cancel, job.finished_at = "", False, None
            self._queue.put(job.id)
            self._publish(job)
        self._ensure_workers()
        return True

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.state in TERMINAL:
                return False
            job._cancel = True
            if job.state == QUEUED:
                job.state, job.stage = CANCELLED, "cancelled"
                job.finished_at = time.time()
            else:
                job.detail = "cancelling..."
            self._publish(job)
            return True

    def cancel_all(self) -> int:
        with self._lock:
            return sum(1 for jid, job in self._jobs.items() if job.state not in TERMINAL and self.cancel(jid))

    def clear_finished(self) -> int:
        with self._lock:
            finished = [jid for jid, job in self._jobs.items() if job.state in TERMINAL]
            for jid in finished:
                self._jobs.pop(jid, None)
                if jid in self._order:
                    self._order.remove(jid)
        self._publish_raw({"type": "cleared", "ids": finished})
        return len(finished)

    def snapshot(self) -> dict:
        with self._lock:
            jobs = [self._jobs[jid].to_dict() for jid in self._order if jid in self._jobs]
        counts: dict[str, int] = {}
        for job in jobs:
            counts[job["state"]] = counts.get(job["state"], 0) + 1
        active = counts.get(RUNNING, 0) + counts.get(QUEUED, 0)
        return {"jobs": jobs, "counts": counts, "active": active}

    def completed_paths(self) -> list[Path]:
        with self._lock:
            return [
                Path(job.output_path)
                for jid in self._order
                if (job := self._jobs.get(jid)) and job.state in {DONE, SKIPPED} and job.output_path
            ]

    # ---------------------------------------------------------------- events
    def subscribe(self) -> queue.Queue[dict]:
        q: queue.Queue[dict] = queue.Queue(maxsize=512)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _publish(self, job: Job) -> None:
        self._publish_raw({"type": "job", "job": job.to_dict()})

    def _publish_raw(self, payload: dict) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:
                # A stalled browser tab must not block conversions.
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except (queue.Empty, queue.Full):
                    pass

    def stream(self, heartbeat: float = 15.0) -> Iterator[dict]:
        q = self.subscribe()
        try:
            yield {"type": "snapshot", **self.snapshot()}
            while True:
                try:
                    yield q.get(timeout=heartbeat)
                except queue.Empty:
                    yield {"type": "ping"}
        finally:
            self.unsubscribe(q)

    def shutdown(self) -> None:
        self._stop.set()
