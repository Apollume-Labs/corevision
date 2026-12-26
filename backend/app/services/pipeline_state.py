"""The states of a pipeline, the only functions that change them, and what an active one blocks."""

from collections.abc import Set
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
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


def begin_run(db: Session, pipeline_id: int, *, above: int = 0) -> int | None:
    """Move a pipeline to STARTING and number the new run. None if its state does not allow that.

    The state is tested and changed by one UPDATE, so of two simultaneous callers one wins.
    `above` is a number that is known to be used already. The caller commits.
    """
    run_id = db.scalar(
        update(Pipeline)
        .where(Pipeline.id == pipeline_id, Pipeline.state.in_(TRANSITIONS[S.STARTING]))
        .values(
            state=S.STARTING,
            run_id=func.greatest(Pipeline.run_id, above) + 1,
            last_error=None,
            started_at=None,
            stopped_at=None,
        )
        .returning(Pipeline.run_id)
        .execution_options(synchronize_session=False)
    )
    db.expire_all()
    return run_id


def transition(
    db: Session,
    pipeline_id: int,
    run_id: int,
    target: PipelineState,
    *,
    error: str | None = None,
    sources: Set[PipelineState] | None = None,
) -> bool:
    """Move one run to `target`. False if that run is over or its state does not allow it.

    `sources` narrows the states to start from. The caller commits. To start, use `begin_run`.
    """
    if target is S.STARTING:
        raise ValueError("begin_run starts a pipeline")
    values: dict[str, Any] = {"state": target}
    now = datetime.now(UTC)
    if target is S.RUNNING:
        values["started_at"] = now
    elif target is S.STOPPED:
        values["stopped_at"] = now
    elif target is S.ERROR:
        values |= {"last_error": mask_credentials(error or "Unknown error"), "stopped_at": now}
    changed = db.scalar(
        update(Pipeline)
        .where(
            Pipeline.id == pipeline_id,
            Pipeline.run_id == run_id,
            Pipeline.state.in_(TRANSITIONS[target] & (sources or TRANSITIONS[target])),
        )
        .values(**values)
        .returning(Pipeline.id)
        .execution_options(synchronize_session=False)
    )
    db.expire_all()
    return changed is not None


def report_failure(db: Session, pipeline_id: int, run_id: int, error: str) -> bool:
    """A run broke by itself. Ignored once it is being stopped: its end is then expected."""
    return transition(
        db, pipeline_id, run_id, S.ERROR, error=error, sources={S.STARTING, S.RUNNING}
    )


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
