"""The states of a pipeline, the only function that changes them, and what an active one blocks."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.redact import mask_credentials
from app.models.pipeline import Pipeline, PipelineState

S = PipelineState

# The runtime may hold resources in these states.
ACTIVE_STATES = frozenset({S.STARTING, S.RUNNING, S.STOPPING})

# New state: the states it can be reached from.
TRANSITIONS: dict[PipelineState, frozenset[PipelineState]] = {
    S.STARTING: frozenset({S.CREATED, S.STOPPED, S.ERROR}),
    S.RUNNING: frozenset({S.STARTING}),
    S.STOPPING: frozenset({S.STARTING, S.RUNNING}),
    S.STOPPED: frozenset({S.STOPPING}),
    S.ERROR: frozenset(S),
}


def transition(
    db: Session, pipeline_id: int, target: PipelineState, *, error: str | None = None
) -> bool:
    """Move a pipeline to `target`, or return False if its current state does not allow that.

    The state is tested and changed by one UPDATE, so of two simultaneous callers one wins.
    The caller commits.
    """
    values: dict[str, Any] = {"state": target}
    now = datetime.now(UTC)
    if target is S.STARTING:
        values |= {"last_error": None, "started_at": None, "stopped_at": None}
    elif target is S.RUNNING:
        values["started_at"] = now
    elif target is S.STOPPED:
        values["stopped_at"] = now
    elif target is S.ERROR:
        values |= {"last_error": mask_credentials(error or "Unknown error"), "stopped_at": now}
    result = db.execute(
        update(Pipeline)
        .where(Pipeline.id == pipeline_id, Pipeline.state.in_(TRANSITIONS[target]))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    db.expire_all()
    assert isinstance(result, CursorResult)  # noqa: S101
    return result.rowcount == 1


def refuse_if_in_use(db: Session, kind: str, name: str, uses_it: Any) -> None:
    pipelines = db.execute(
        select(Pipeline.id, Pipeline.name)
        .where(uses_it, Pipeline.state.in_(ACTIVE_STATES))
        .order_by(Pipeline.id)
    ).all()
    if pipelines:
        names = ", ".join(f"'{pipeline.name}'" for pipeline in pipelines)
        raise Conflict(
            f"{kind}_in_use",
            f"The {kind} '{name}' is in use. Stop these pipelines first: {names}.",
            pipelines=[{"id": pipeline.id, "name": pipeline.name} for pipeline in pipelines],
        )
