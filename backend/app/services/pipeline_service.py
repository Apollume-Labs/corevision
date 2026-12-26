import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import BadGateway, Conflict, NotFound, Unavailable
from app.core.redact import mask_credentials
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
from app.schemas.pipeline import PipelineCreate, PipelineUpdate
from app.services.pipeline_state import ACTIVE_STATES, transition

logger = logging.getLogger(__name__)


class PipelineService:
    def __init__(self, db: Session, runtime: RuntimeClient, settings: Settings) -> None:
        self.db = db
        self.runtime = runtime
        self.settings = settings

    def create(self, data: PipelineCreate) -> Pipeline:
        lock_configuration(self.db)
        pipeline = Pipeline()
        self._apply(pipeline, data.model_dump())
        self.db.add(pipeline)
        self._commit(pipeline.name)
        return pipeline

    def get(self, pipeline_id: int) -> Pipeline:
        pipeline = self.db.get(Pipeline, pipeline_id)
        if pipeline is None:
            raise NotFound("pipeline_not_found", f"Pipeline {pipeline_id} does not exist.")
        return pipeline

    def list_all(self, limit: int, offset: int) -> list[Pipeline]:
        return [
            *self.db.scalars(select(Pipeline).order_by(Pipeline.id).limit(limit).offset(offset))
        ]

    def update(self, pipeline_id: int, data: PipelineUpdate) -> Pipeline:
        lock_configuration(self.db)
        pipeline = self.get(pipeline_id)
        _refuse_if_active(pipeline)
        self._apply(pipeline, data.model_dump(exclude_unset=True))
        self._commit(pipeline.name)
        return pipeline

    def delete(self, pipeline_id: int) -> None:
        lock_configuration(self.db)
        pipeline = self.get(pipeline_id)
        _refuse_if_active(pipeline)
        self.db.delete(pipeline)
        self.db.commit()

    def start(self, pipeline_id: int) -> Pipeline:
        lock_configuration(self.db)
        pipeline = self.get(pipeline_id)
        if pipeline.state not in ACTIVE_STATES:
            _refuse_if_incomplete(pipeline)
        self._move(pipeline, PipelineState.STARTING, "started")
        spec = _spec(pipeline)
        self.db.commit()

        self._call_runtime(pipeline_id, lambda: self.runtime.start(spec))
        logger.info("Pipeline is starting", extra={"pipeline_id": pipeline_id})
        self.db.expire_all()
        now = self.db.scalar(select(Pipeline.state).where(Pipeline.id == pipeline_id))
        if now in (None, PipelineState.STOPPING, PipelineState.STOPPED):
            # Stopped or deleted while it was launching: that stop may have come too early.
            self._call_runtime(pipeline_id, lambda: self.runtime.stop(pipeline_id))
        return self.get(pipeline_id)

    def stop(self, pipeline_id: int) -> Pipeline:
        self._move(self.get(pipeline_id), PipelineState.STOPPING, "stopped")
        self.db.commit()
        self._call_runtime(pipeline_id, lambda: self.runtime.stop(pipeline_id))
        transition(self.db, pipeline_id, PipelineState.STOPPED)
        self.db.commit()
        logger.info("Pipeline stopped", extra={"pipeline_id": pipeline_id})
        return self.get(pipeline_id)

    def restart(self, pipeline_id: int) -> Pipeline:
        if self.get(pipeline_id).state in (PipelineState.STARTING, PipelineState.RUNNING):
            self.stop(pipeline_id)
        return self.start(pipeline_id)

    def _move(self, pipeline: Pipeline, target: PipelineState, verb: str) -> None:
        if not transition(self.db, pipeline.id, target):
            raise Conflict(
                "invalid_state",
                f"Pipeline '{pipeline.name}' is {pipeline.state} and cannot be {verb} now.",
                state=pipeline.state,
            )

    def _call_runtime(self, pipeline_id: int, call: Callable[[], None]) -> None:
        """Whatever goes wrong, the pipeline ends in ERROR with a reason."""
        try:
            call()
        except Exception as error:
            known = isinstance(error, RuntimeUnavailable | RuntimeFailed)
            message = mask_credentials(str(error)) if known else "Unexpected error, see the log."
            transition(self.db, pipeline_id, PipelineState.ERROR, error=message)
            self.db.commit()
            logger.warning("Pipeline failed: %s", message, extra={"pipeline_id": pipeline_id})
            if isinstance(error, RuntimeUnavailable):
                raise Unavailable("runtime_unavailable", message) from error
            if isinstance(error, RuntimeFailed):
                raise BadGateway("runtime_failed", message) from error
            raise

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
        if "batch_size" in values:
            pipeline.fixed_batch_size = values.pop("batch_size")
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

    def _commit(self, name: str) -> None:
        try:
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            if violated_constraint(error) != "ix_pipelines_name":
                raise
            raise Conflict("name_taken", f"A pipeline named '{name}' already exists.") from None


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
