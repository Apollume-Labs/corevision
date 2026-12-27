"""What pipelines are doing right now. Kept in memory only, and lost when the backend restarts."""

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.models.pipeline import PipelineState
from app.schemas.runtime import CameraState, DetectionEvent, RunStatus

# About ten seconds of one camera. A client that is further behind loses the oldest events.
MAX_WAITING = 250


# Why a WebSocket is closed.
NEW_RUN = (4001, "new run")
DELETED = (4404, "The pipeline was deleted.")


class Listener:
    """One client that follows one run. Belongs to the event loop that made it."""

    def __init__(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.events: asyncio.Queue[str] = asyncio.Queue(MAX_WAITING)
        self.ended: asyncio.Future[tuple[int, str]] = self._loop.create_future()

    def add(self, event: str) -> None:
        if self.events.full():
            self.events.get_nowait()
        self.events.put_nowait(event)

    def end(self, reason: tuple[int, str]) -> None:
        """From any thread."""
        self._loop.call_soon_threadsafe(self._end, reason)

    def _end(self, reason: tuple[int, str]) -> None:
        if not self.ended.done():
            self.ended.set_result(reason)


@dataclass
class _Run:
    run_id: int
    status: RunStatus | None = None
    latest: dict[int, DetectionEvent] = field(default_factory=dict)  # by camera
    recorded: object = None
    seen: dict[int, tuple[datetime, CameraState]] = field(default_factory=dict)  # by camera
    # Kept with the run: a listener of an older run can never get events of a newer one.
    listeners: set[Listener] = field(default_factory=set)


class Live:
    """Only news about the current run of a pipeline counts.

    Events are added and listened to in the event loop. The rest may be called from any thread.
    """

    def __init__(self) -> None:
        self.runtime_answers = False  # as of the last comparison with it
        self._lock = threading.Lock()
        self._runs: dict[int, _Run] = {}
        self._highest: dict[int, int] = {}
        self._deleted: set[int] = set()  # the database never uses a number again

    def set_current(self, pipeline_id: int, run_id: int) -> None:
        with self._lock:
            if pipeline_id in self._deleted:
                return  # the caller read the database before that
            run = self._runs.get(pipeline_id)
            if run is None or run.run_id < run_id:
                self._runs[pipeline_id] = _Run(run_id)
                _end(run, NEW_RUN)

    def forget(self, pipeline_id: int) -> None:
        with self._lock:
            self._deleted.add(pipeline_id)
            _end(self._runs.pop(pipeline_id, None), DELETED)

    def saw_run(self, pipeline_id: int, run_id: int) -> None:
        with self._lock:
            self._highest[pipeline_id] = max(run_id, self._highest.get(pipeline_id, 0))

    def highest_run(self, pipeline_id: int) -> int:
        """The runtime can know higher numbers than a database that was made anew."""
        return self._highest.get(pipeline_id, 0)

    def update(self, status: RunStatus) -> bool:
        """True if the database does not have this yet: a new state, or a camera lost or back."""
        run = self._current(status.pipeline_id, status.run_id)
        if run is None:
            return False
        run.status = status
        if status.state in (PipelineState.STARTING, PipelineState.RUNNING):
            # The runtime repeats the status of a run that has ended: that is no news.
            now = datetime.now(UTC)
            run.seen |= {c.camera_id: (now, c) for c in status.cameras if status.tells_about(c)}
        return run.recorded != _to_record(status)

    def recorded(self, status: RunStatus) -> None:
        if run := self._current(status.pipeline_id, status.run_id):
            run.recorded = _to_record(status)

    def last_seen(self, pipeline_id: int, camera_id: int) -> tuple[datetime, CameraState] | None:
        """The last report about a camera in the current run, and when it came."""
        run = self._runs.get(pipeline_id)
        return run.seen.get(camera_id) if run else None

    def running(self, pipeline_id: int) -> RunStatus | None:
        run = self._runs.get(pipeline_id)
        status = run.status if run else None
        return status if status and status.state is PipelineState.RUNNING else None

    def add_event(self, run_id: int, event: DetectionEvent) -> None:
        run = self._current(event.pipeline_id, run_id)
        if run is None:
            return
        run.latest[event.camera_id] = event
        if run.listeners:
            text = event.model_dump_json()
            for listener in run.listeners:
                listener.add(text)

    def latest_events(self, pipeline_id: int) -> list[DetectionEvent]:
        run = self._runs.get(pipeline_id)
        # list() first: another thread may add a camera meanwhile.
        return sorted(list(run.latest.values()), key=lambda e: e.camera_id) if run else []

    @contextmanager
    def listen(self, pipeline_id: int) -> Iterator[Listener]:
        """Follow the current run, or the first one if there was none yet."""
        listener = Listener()
        with self._lock:
            run = self._runs.setdefault(pipeline_id, _Run(0))
            run.listeners.add(listener)
        try:
            yield listener
        finally:
            with self._lock:
                run.listeners.discard(listener)

    def _current(self, pipeline_id: int, run_id: int) -> _Run | None:
        run = self._runs.get(pipeline_id)
        return run if run and run.run_id == run_id else None


def _end(run: _Run | None, reason: tuple[int, str]) -> None:
    for listener in run.listeners if run else ():
        listener.end(reason)


def _to_record(status: RunStatus) -> object:
    cameras = [(camera.camera_id, camera.online, camera.reason) for camera in status.cameras]
    return status.state, status.last_error, cameras
