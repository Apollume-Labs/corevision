"""What pipelines are doing right now. Kept in memory only, and lost when the backend restarts."""

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from app.models.pipeline import PipelineState
from app.schemas.runtime import DetectionEvent, RunStatus

# About ten seconds of one camera. A client that is further behind loses the oldest events.
MAX_WAITING = 250


@dataclass
class _Run:
    run_id: int
    status: RunStatus | None = None
    latest: dict[int, DetectionEvent] = field(default_factory=dict)  # by camera
    recorded: object = None


class Live:
    """Only news about the current run of a pipeline counts.

    Events are added and listened to in the event loop. The rest may be called from any thread.
    """

    def __init__(self) -> None:
        self.runtime_answers = False  # as of the last comparison with it
        self._lock = threading.Lock()
        self._runs: dict[int, _Run] = {}
        self._highest: dict[int, int] = {}
        self._listeners: dict[int, set[asyncio.Queue[str]]] = {}

    def set_current(self, pipeline_id: int, run_id: int) -> None:
        with self._lock:
            run = self._runs.get(pipeline_id)
            if run is None or run.run_id < run_id:
                self._runs[pipeline_id] = _Run(run_id)

    def forget(self, pipeline_id: int) -> None:
        with self._lock:
            self._runs.pop(pipeline_id, None)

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
        return run.recorded != _to_record(status)

    def recorded(self, status: RunStatus) -> None:
        if run := self._current(status.pipeline_id, status.run_id):
            run.recorded = _to_record(status)

    def running(self, pipeline_id: int) -> RunStatus | None:
        run = self._runs.get(pipeline_id)
        status = run.status if run else None
        return status if status and status.state is PipelineState.RUNNING else None

    def add_event(self, run_id: int, event: DetectionEvent) -> None:
        run = self._current(event.pipeline_id, run_id)
        if run is None:
            return
        run.latest[event.camera_id] = event
        if listeners := self._listeners.get(event.pipeline_id):
            text = event.model_dump_json()
            for queue in listeners:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(text)

    def latest_events(self, pipeline_id: int) -> list[DetectionEvent]:
        run = self._runs.get(pipeline_id)
        # list() first: another thread may add a camera meanwhile.
        return sorted(list(run.latest.values()), key=lambda e: e.camera_id) if run else []

    @contextmanager
    def listen(self, pipeline_id: int) -> Iterator[asyncio.Queue[str]]:
        queue: asyncio.Queue[str] = asyncio.Queue(MAX_WAITING)
        listeners = self._listeners.setdefault(pipeline_id, set())
        listeners.add(queue)
        try:
            yield queue
        finally:
            listeners.discard(queue)

    def _current(self, pipeline_id: int, run_id: int) -> _Run | None:
        run = self._runs.get(pipeline_id)
        return run if run and run.run_id == run_id else None


def _to_record(status: RunStatus) -> object:
    cameras = [(camera.camera_id, camera.online, camera.reason) for camera in status.cameras]
    return status.state, status.last_error, cameras
