import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import BadGateway, Conflict, Invalid, NotFound, Unavailable
from app.core.redact import mask_credentials
from app.extensions.manager import Extensions
from app.infrastructure.database import lock_configuration, violated_constraint
from app.infrastructure.runtime_client import (
    CameraSource,
    PipelineSpec,
    RuntimeClient,
    RuntimeFailed,
    RuntimeUnavailable,
)
from app.models.camera import Camera
from app.models.model import Model
from app.models.pipeline import Pipeline, PipelineCamera, PipelineState
from app.schemas.pipeline import (
    PipelineCreate,
    PipelineDisplay,
    PipelineMetrics,
    PipelineResponse,
    PipelineUpdate,
)
from app.schemas.runtime import DetectionEvent
from app.services.live import Live
from app.services.pipeline_state import ACTIVE_STATES, begin_run, report_failure, transition
from app.services.runtime_sync import record_last_seen

logger = logging.getLogger(__name__)


class PipelineService:
    def __init__(
        self,
        db: Session,
        runtime: RuntimeClient,
        settings: Settings,
        live: Live,
        extensions: Extensions,
    ) -> None:
        self.db = db
        self.runtime = runtime
        self.settings = settings
        self.live = live
        self.extensions = extensions

    def create(self, data: PipelineCreate) -> PipelineResponse:
        lock_configuration(self.db)
        pipeline = Pipeline()
        self._apply(pipeline, data.model_dump())
        self.db.add(pipeline)
        return self._commit(pipeline)

    def get(self, pipeline_id: int) -> Pipeline:
        pipeline = self.db.get(Pipeline, pipeline_id)
        if pipeline is None:
            raise NotFound("pipeline_not_found", f"Pipeline {pipeline_id} does not exist.")
        return pipeline

    def list_all(self, limit: int, offset: int) -> list[Pipeline]:
        return [
            *self.db.scalars(select(Pipeline).order_by(Pipeline.id).limit(limit).offset(offset))
        ]

    def update(self, pipeline_id: int, data: PipelineUpdate) -> PipelineResponse:
        lock_configuration(self.db)
        pipeline = self.get(pipeline_id)
        _refuse_if_active(pipeline)
        changes = data.model_dump(exclude_unset=True)
        before = {field: getattr(pipeline, field) for field in changes}
        self._apply(pipeline, changes)
        response = self._commit(pipeline, before)
        self.extensions.after_change()
        return response

    def delete(self, pipeline_id: int) -> None:
        lock_configuration(self.db)
        pipeline = self.get(pipeline_id)
        _refuse_if_active(pipeline)
        self.extensions.before_delete(self.db, "pipeline", pipeline_id, pipeline.name)
        self.db.delete(pipeline)
        self.db.commit()
        self.live.forget(pipeline_id)
        self.extensions.after_change()

    def start(self, pipeline_id: int) -> Pipeline:
        lock_configuration(self.db)
        pipeline = self.get(pipeline_id)
        if pipeline.state not in ACTIVE_STATES:
            _refuse_if_incomplete(pipeline)
        run_id = begin_run(self.db, pipeline_id, above=self.live.highest_run(pipeline_id))
        if run_id is None:
            raise _invalid_state(pipeline, "started")
        spec = _spec(pipeline)
        self.db.commit()
        self.live.set_current(pipeline_id, run_id)

        log = {"pipeline_id": pipeline_id, "run_id": run_id}
        try:
            self.runtime.start(spec)
        except Exception as error:
            if isinstance(error, RuntimeFailed):
                self.live.saw_run(pipeline_id, error.known_run)
            failed = report_failure(self.db, pipeline_id, run_id, _message(error))
            if failed:
                record_last_seen(self.db, self.live, [pipeline_id])
            self.db.commit()
            logger.warning("Pipeline did not start: %s", _message(error), extra=log)
            if failed or not isinstance(error, RuntimeUnavailable | RuntimeFailed):
                raise _api_error(error) from error
            # Otherwise this run was stopped while it was launching: that is why it failed.
        else:
            logger.info("Pipeline is starting", extra=log)
            if not self._is_wanted(pipeline_id, run_id):
                # The stop may have come before there was anything to stop.
                self._stop_run(pipeline_id, run_id)
        self.db.expire_all()
        return self.get(pipeline_id)

    def stop(self, pipeline_id: int) -> Pipeline:
        pipeline = self.get(pipeline_id)
        run_id = pipeline.run_id
        if not transition(self.db, pipeline_id, run_id, PipelineState.STOPPING):
            raise _invalid_state(pipeline, "stopped")
        self.db.commit()
        self._stop_run(pipeline_id, run_id)
        if transition(self.db, pipeline_id, run_id, PipelineState.STOPPED):
            record_last_seen(self.db, self.live, [pipeline_id])
        self.db.commit()
        logger.info("Pipeline stopped", extra={"pipeline_id": pipeline_id, "run_id": run_id})
        return self.get(pipeline_id)

    def restart(self, pipeline_id: int) -> Pipeline:
        if self.get(pipeline_id).state in (PipelineState.STARTING, PipelineState.RUNNING):
            self.stop(pipeline_id)
        return self.start(pipeline_id)

    def latest_events(self, pipeline_id: int) -> list[DetectionEvent]:
        self.get(pipeline_id)
        return self.live.latest_events(pipeline_id)

    def metrics(self, pipeline_id: int) -> PipelineMetrics:
        pipeline = self.get(pipeline_id)
        running = pipeline.state is PipelineState.RUNNING
        status = self.live.running(pipeline_id) if running else None
        if status is None:
            return PipelineMetrics(last_error=pipeline.last_error)
        return PipelineMetrics(
            fps_per_camera={camera.camera_id: camera.fps or 0 for camera in status.cameras},
            avg_inference_latency_ms=status.metrics.avg_inference_latency_ms,
            frames_dropped=status.metrics.frames_dropped,
            pipeline_uptime_seconds=status.metrics.pipeline_uptime_seconds,
            display_min_score=status.display_min_score,
            display_follow=status.display_follow,
            last_error=pipeline.last_error,
        )

    def set_display(self, pipeline_id: int, wanted: PipelineDisplay) -> PipelineDisplay:
        pipeline = self.get(pipeline_id)
        run_id = pipeline.run_id
        if pipeline.state is not PipelineState.RUNNING:
            raise _invalid_state(pipeline, "displayed differently")
        if "min_score" in wanted.model_fields_set and wanted.min_score < pipeline.threshold:
            raise Invalid(
                "below_threshold",
                f"min_score must be at least {pipeline.threshold}, the threshold of the pipeline. "
                "Objects with a lower score are not detected at all.",
            )
        if wanted.follow and wanted.follow.camera_id not in pipeline.camera_ids:
            raise Invalid("camera_not_used", "The pipeline does not use this camera.")
        shown = PipelineDisplay(min_score=pipeline.threshold)
        self.db.commit()  # free the connection while the runtime answers
        changes = wanted.model_dump(exclude_unset=True)
        try:
            self.runtime.set_display(pipeline_id, run_id, changes)
        except (RuntimeUnavailable, RuntimeFailed) as error:
            raise _api_error(error) from error
        # The next status of the runtime says the same. Until then, answer with the new values.
        if (status := self.live.running(pipeline_id)) and status.run_id == run_id:
            if "min_score" in changes:
                status.display_min_score = wanted.min_score
            if "follow" in changes:
                status.display_follow = wanted.follow
            if status.display_min_score is not None:
                shown.min_score = status.display_min_score
            shown.follow = status.display_follow
            return shown
        return shown.model_copy(update={name: getattr(wanted, name) for name in changes})

    def _is_wanted(self, pipeline_id: int, run_id: int) -> bool:
        now = self.db.execute(
            select(Pipeline.run_id, Pipeline.state).where(Pipeline.id == pipeline_id)
        ).one_or_none()
        self.db.commit()
        return (
            now is not None
            and now.run_id == run_id
            and now.state in (PipelineState.STARTING, PipelineState.RUNNING)
        )

    def _stop_run(self, pipeline_id: int, run_id: int) -> None:
        try:
            self.runtime.stop(pipeline_id, run_id)
        except Exception as error:
            message = _message(error)
            if transition(self.db, pipeline_id, run_id, PipelineState.ERROR, error=message):
                record_last_seen(self.db, self.live, [pipeline_id])
            self.db.commit()
            logger.warning(
                "Pipeline did not stop: %s",
                message,
                extra={"pipeline_id": pipeline_id, "run_id": run_id},
            )
            raise _api_error(error) from error

    def _apply(self, pipeline: Pipeline, values: dict[str, Any]) -> None:
        """Set the given fields. The configuration lock must be held."""
        if "model_id" in values:
            if self.db.get(Model, values["model_id"]) is None:
                raise NotFound("model_not_found", f"Model {values['model_id']} does not exist.")
            pipeline.missing_model = None
        if "output_rtsp_port" in values:
            values["output_rtsp_port"] = self._port(values["output_rtsp_port"], pipeline.id)
        if "camera_ids" in values:
            self._set_cameras(pipeline, values.pop("camera_ids"))
        for field, value in values.items():
            setattr(pipeline, field, value)

    def _set_cameras(self, pipeline: Pipeline, camera_ids: list[int]) -> None:
        known = set(self.db.scalars(select(Camera.id).where(Camera.id.in_(camera_ids))))
        if unknown := [camera_id for camera_id in camera_ids if camera_id not in known]:
            raise NotFound(
                "camera_not_found",
                f"These cameras do not exist: {', '.join(map(str, unknown))}.",
                camera_ids=unknown,
            )
        if pipeline.places:
            # Free the old positions before the new ones are inserted.
            pipeline.places.clear()
            self.db.flush()
        pipeline.places = [
            PipelineCamera(position=position, camera_id=camera_id)
            for position, camera_id in enumerate(camera_ids)
        ]

    def _port(self, wanted: int | None, pipeline_id: int | None) -> int:
        owners = {
            port: name
            for port, name, owner_id in self.db.execute(
                select(Pipeline.output_rtsp_port, Pipeline.name, Pipeline.id)
            )
            if owner_id != pipeline_id
        }
        if wanted is not None:
            if wanted in owners:
                raise Conflict(
                    "port_taken", f"Port {wanted} belongs to pipeline '{owners[wanted]}'."
                )
            return wanted
        low, high = self.settings.output_rtsp_port_min, self.settings.output_rtsp_port_max
        for port in range(low, high + 1):
            if port not in owners:
                return port
        raise Conflict("no_free_port", f"All output ports from {low} to {high} are in use.")

    def _commit(self, pipeline: Pipeline, before: dict[str, Any] | None = None) -> PipelineResponse:
        """`before`: the old values of the fields that an update sets."""
        name = pipeline.name
        try:
            self.db.flush()
        except IntegrityError as error:
            self.db.rollback()
            if violated_constraint(error) != "ix_pipelines_name":
                raise
            raise Conflict("name_taken", f"A pipeline named '{name}' already exists.") from None
        # Before the commit, as somebody could delete it right after.
        self.db.refresh(pipeline)  # its cameras and model may be others now
        response = PipelineResponse.model_validate(pipeline)
        if before is not None:
            changed = {field for field, old in before.items() if getattr(pipeline, field) != old}
            self.extensions.pipeline_changed(self.db, pipeline.id, frozenset(changed))
        self.db.commit()
        return response


def _message(error: Exception) -> str:
    """For users: only the messages of known errors."""
    if isinstance(error, RuntimeUnavailable | RuntimeFailed):
        return mask_credentials(str(error))
    return "Unexpected error, see the log."


def _api_error(error: Exception) -> Exception:
    if isinstance(error, RuntimeUnavailable):
        return Unavailable("runtime_unavailable", _message(error))
    if isinstance(error, RuntimeFailed):
        return BadGateway("runtime_failed", _message(error))
    return error


def _invalid_state(pipeline: Pipeline, verb: str) -> Conflict:
    return Conflict(
        "invalid_state",
        f"Pipeline '{pipeline.name}' is {pipeline.state} and cannot be {verb} now.",
        state=pipeline.state,
    )


def _refuse_if_active(pipeline: Pipeline) -> None:
    if pipeline.state in ACTIVE_STATES:
        raise Conflict(
            "pipeline_active",
            f"Pipeline '{pipeline.name}' is {pipeline.state}. Stop it first.",
            state=pipeline.state,
        )


def _refuse_if_incomplete(pipeline: Pipeline) -> None:
    if missing := pipeline.missing or ([] if pipeline.places else ["a camera"]):
        raise Conflict(
            "pipeline_incomplete",
            f"Pipeline '{pipeline.name}' cannot start. Missing: {', '.join(missing)}.",
            missing=missing,
        )
    if disabled := [camera for camera in pipeline.cameras if not camera.enabled]:
        names = ", ".join(f"'{camera.name}'" for camera in disabled)
        raise Conflict(
            "camera_disabled",
            f"Pipeline '{pipeline.name}' cannot start. Disabled cameras: {names}.",
            cameras=[{"id": camera.id, "name": camera.name} for camera in disabled],
        )


def _spec(pipeline: Pipeline) -> PipelineSpec:
    model = pipeline.model
    assert model is not None  # noqa: S101 - _refuse_if_incomplete checked it
    return PipelineSpec(
        pipeline_id=pipeline.id,
        run_id=pipeline.run_id,
        name=pipeline.name,
        cameras=tuple(CameraSource(c.id, c.name, c.rtsp_url) for c in pipeline.cameras),
        triton_model_name=model.triton_model_name,
        triton_model_version=model.triton_model_version,
        labels_file=model.labels_file,
        input_shape=model.input_shape,
        parser_type=model.parser_type,
        batch_size=pipeline.batch_size,
        infer_interval=pipeline.infer_interval,
        threshold=pipeline.threshold,
        tracker_enabled=pipeline.tracker_enabled,
        output_rtsp_port=pipeline.output_rtsp_port,
        width=pipeline.width,
        height=pipeline.height,
    )
