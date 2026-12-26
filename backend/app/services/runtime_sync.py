"""Brings what the video runtime says into the database. The rules are in docs/adr/0003."""

import asyncio
import logging
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.redact import mask_credentials
from app.infrastructure.runtime_client import RuntimeClient, RuntimeFailed, RuntimeUnavailable
from app.models.camera import Camera, CameraStatus
from app.models.pipeline import Pipeline, PipelineCamera, PipelineState
from app.schemas.runtime import CameraState, RunStatus
from app.services.live import Live
from app.services.pipeline_state import ACTIVE_STATES, report_failure, transition

S = PipelineState

POLL_SECONDS = 5
GRACE_SECONDS = 10  # for a start that is still on its way to the runtime
UNREACHABLE_SECONDS = 15
# What the runtime reports, see docs/adr/0003, when a stop has failed for good.
CANNOT_END = "The video process cannot be ended. Restart the video runtime."

logger = logging.getLogger(__name__)


def record(engine: Engine, live: Live, statuses: Iterable[RunStatus]) -> None:
    """Write new states of pipelines and cameras."""
    with Session(engine) as db:
        for status in statuses:
            _record_state(db, status)
            # In one order, so that two pipelines with the same cameras cannot block each other.
            for camera in sorted(status.cameras, key=lambda c: c.camera_id):
                # Without a running pipeline "offline" only means something with a reason.
                if status.state is S.RUNNING or camera.reason:
                    _record_camera(db, status.pipeline_id, camera)
            db.commit()
            live.recorded(status)


def _record_state(db: Session, status: RunStatus) -> None:
    run = (db, status.pipeline_id, status.run_id)
    changed = False
    if status.state is S.RUNNING:
        changed = transition(*run, S.RUNNING)
    elif status.state is S.ERROR and status.last_error == CANNOT_END:
        # Something of the run is left, so it must not look stopped.
        changed = transition(*run, S.ERROR, error=CANNOT_END, sources=ACTIVE_STATES)
    elif status.state in (S.ERROR, S.STOPPED):
        # A run that is being stopped has ended, one way or the other. Any other did not mean to.
        changed = transition(*run, S.STOPPED) or report_failure(
            *run, status.last_error or "The video runtime was stopped."
        )
    if changed:
        _log(status.pipeline_id, status.run_id, f"The runtime reports {status.state}")


def _record_camera(db: Session, pipeline_id: int, camera: CameraState) -> None:
    status = CameraStatus.ONLINE if camera.online else CameraStatus.OFFLINE
    reason = None if camera.online else mask_credentials(camera.reason or "no video received")
    db.execute(
        update(Camera)
        .where(
            Camera.id == camera.camera_id,
            Camera.id.in_(
                select(PipelineCamera.camera_id).where(PipelineCamera.pipeline_id == pipeline_id)
            ),
            or_(Camera.status != status, Camera.status_reason.is_distinct_from(reason)),
        )
        .values(status=status, status_reason=reason, checked_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )


@dataclass(frozen=True)
class _Known:
    """A pipeline as the database has it."""

    id: int
    run_id: int
    state: PipelineState


class Reconciler:
    """Compares the database with the runtime, because reports can get lost."""

    def __init__(self, engine: Engine, runtime: RuntimeClient, live: Live) -> None:
        self._engine = engine
        self._runtime = runtime
        self._live = live
        self._first_seen: dict[tuple[int, int], float] = {}
        self._last_answer = time.monotonic()
        self._reachable = True

    async def run(self, interval: float) -> None:
        while True:
            try:
                await asyncio.to_thread(self.check)
            except Exception:
                logger.exception("Comparing with the video runtime failed")
            await asyncio.sleep(interval)

    def check(self) -> None:
        # Ask first, read the database second: then a run it does not know is an old one.
        listed = self._ask()
        with Session(self._engine) as db:
            columns = select(Pipeline.id, Pipeline.run_id, Pipeline.state)
            pipelines = {row.id: _Known(*row) for row in db.execute(columns)}
        for pipeline in pipelines.values():
            self._live.set_current(pipeline.id, pipeline.run_id)
        active = [p for p in pipelines.values() if p.state in ACTIVE_STATES]
        now = time.monotonic()
        self._first_seen = {
            (p.id, p.run_id): self._first_seen.get((p.id, p.run_id), now) for p in active
        }

        if listed is None:
            if now - self._last_answer >= UNREACHABLE_SECONDS:
                # A new run may have been started since the last answer.
                since = now - UNREACHABLE_SECONDS
                old = [p for p in active if self._first_seen[p.id, p.run_id] <= since]
                self._fail(old, "The video runtime cannot be reached.")
            return
        self._compare(pipelines, listed)
        known = {(status.pipeline_id, status.run_id) for status in listed}
        lost = [
            p
            for p in active
            if (p.id, p.run_id) not in known
            and now - self._first_seen[p.id, p.run_id] >= GRACE_SECONDS
        ]
        # Nothing is left of a run that the runtime does not know, so a stop has succeeded.
        self._fail(lost, "The video runtime was restarted.", stopping_is_done=True)

    def _ask(self) -> list[RunStatus] | None:
        try:
            listed = self._runtime.pipelines()
        except (RuntimeUnavailable, RuntimeFailed) as error:
            if self._reachable:
                logger.warning("No answer from the video runtime: %s", error)
            self._reachable = self._live.runtime_answers = False
            return None
        if not self._reachable:
            logger.info("The video runtime answers")
        self._reachable = self._live.runtime_answers = True
        self._last_answer = time.monotonic()
        return listed

    def _compare(self, pipelines: dict[int, _Known], listed: list[RunStatus]) -> None:
        unwanted = []
        for status in listed:
            self._live.saw_run(status.pipeline_id, status.run_id)
            pipeline = pipelines.get(status.pipeline_id)
            is_current = pipeline is not None and pipeline.run_id == status.run_id
            is_wanted = (
                pipeline is not None and is_current and pipeline.state in (S.STARTING, S.RUNNING)
            )
            if status.state in ACTIVE_STATES and not is_wanted:
                unwanted.append(status)
            elif is_current:
                self._live.update(status)
                record(self._engine, self._live, [status])
        if unwanted:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(self._stop, unwanted))

    def _stop(self, status: RunStatus) -> None:
        """An older run, or one that the backend could not stop or lost track of."""
        run = (status.pipeline_id, status.run_id)
        _log(*run, "Ending a run that is not wanted")
        error = None
        try:
            self._runtime.stop(*run)
        except (RuntimeUnavailable, RuntimeFailed) as failure:
            error = str(failure)
            _log(*run, f"The run did not end: {error}")
        with Session(self._engine) as db:
            if error is None:
                transition(db, *run, S.STOPPED)
            else:
                transition(db, *run, S.ERROR, error=error, sources={S.STOPPING})
            db.commit()

    def _fail(
        self, pipelines: Iterable[_Known], error: str, *, stopping_is_done: bool = False
    ) -> None:
        with Session(self._engine) as db:
            for pipeline in pipelines:
                run = (pipeline.id, pipeline.run_id)
                if stopping_is_done and transition(db, *run, S.STOPPED):
                    _log(*run, "Nothing is left of a run that was being stopped")
                elif transition(db, *run, S.ERROR, error=error, sources=ACTIVE_STATES):
                    _log(*run, error)
            db.commit()


def _log(pipeline_id: int, run_id: int, message: str) -> None:
    logger.info(message, extra={"pipeline_id": pipeline_id, "run_id": run_id})
