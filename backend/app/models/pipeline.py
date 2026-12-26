import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.infrastructure.database import Base
from app.models.camera import Camera
from app.models.model import Model


class PipelineState(enum.StrEnum):
    CREATED = "CREATED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


class PipelineCamera(Base):
    """One place in a pipeline's ordered camera list.

    When the camera is deleted the place stays, with the name of what is missing, so that the
    pipeline cannot silently start with fewer cameras than were asked for.
    """

    __tablename__ = "pipeline_cameras"
    __table_args__ = (
        UniqueConstraint("pipeline_id", "camera_id", name="uq_pipeline_cameras_camera"),
    )

    pipeline_id: Mapped[int] = mapped_column(
        ForeignKey("pipelines.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    camera_id: Mapped[int | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"), index=True
    )
    missing_camera: Mapped[str | None]

    camera: Mapped[Camera | None] = relationship(lazy="joined")


class Pipeline(Base):
    __tablename__ = "pipelines"
    __table_args__ = (UniqueConstraint("output_rtsp_port", name="uq_pipelines_output_rtsp_port"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(unique=True, index=True)

    model_id: Mapped[int | None] = mapped_column(
        ForeignKey("models.id", ondelete="SET NULL"), index=True
    )
    missing_model: Mapped[str | None]

    # NULL means one frame per camera.
    fixed_batch_size: Mapped[int | None] = mapped_column("batch_size")
    infer_interval: Mapped[int] = mapped_column(default=0)
    threshold: Mapped[float] = mapped_column(default=0.5)
    tracker_enabled: Mapped[bool] = mapped_column(default=True)
    output_rtsp_port: Mapped[int]
    width: Mapped[int] = mapped_column(default=1280)
    height: Mapped[int] = mapped_column(default=720)

    # Only app.services.pipeline_state changes this.
    state: Mapped[PipelineState] = mapped_column(
        Enum(PipelineState, name="pipelinestate"), default=PipelineState.CREATED
    )
    # Counts the starts, so that news about an earlier run is not taken for the current one.
    run_id: Mapped[int] = mapped_column(default=0, server_default="0")
    last_error: Mapped[str | None]

    container_id: Mapped[str | None]
    config_path: Mapped[str | None]

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    model: Mapped[Model | None] = relationship(lazy="joined")
    places: Mapped[list[PipelineCamera]] = relationship(
        order_by=PipelineCamera.position,
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )

    @property
    def cameras(self) -> list[Camera]:
        return [place.camera for place in self.places if place.camera]

    @property
    def camera_ids(self) -> list[int]:
        return [camera.id for camera in self.cameras]

    @property
    def batch_size(self) -> int:
        return self.fixed_batch_size or max(len(self.cameras), 1)

    @property
    def missing(self) -> list[str]:
        """Deleted things this pipeline still needs."""
        missing = [f"camera '{p.missing_camera}'" for p in self.places if p.camera is None]
        if self.model is None:
            missing.append(f"model '{self.missing_model}'")
        return missing
