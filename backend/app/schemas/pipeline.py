from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, field_validator

from app.models.pipeline import PipelineState
from app.schemas.common import Follow, Id, Name, Request, Response, reject_null


def _no_duplicates(ids: list[int]) -> list[int]:
    if len(set(ids)) != len(ids):
        raise ValueError("must not contain the same camera twice")
    return ids


CameraIds = Annotated[list[Id], Field(min_length=1, max_length=64), AfterValidator(_no_duplicates)]
BatchSize = Annotated[int, Field(ge=1, le=64)]
InferInterval = Annotated[int, Field(ge=0, le=300, description="Frames to skip between detections")]
Threshold = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Width = Annotated[int, Field(ge=128, le=7680, multiple_of=2)]
Height = Annotated[int, Field(ge=128, le=4320, multiple_of=2)]
OutputPort = Annotated[int, Field(ge=1024, le=65535)]


class PipelineCreate(Request):
    name: Name
    camera_ids: CameraIds
    model_id: Id
    batch_size: BatchSize | None = Field(
        default=None, description="null: one frame per camera, or as many as the model takes"
    )
    infer_interval: InferInterval = 0
    threshold: Threshold = 0.5
    tracker_enabled: bool = True
    output_rtsp_port: OutputPort | None = Field(
        default=None, description="null: the lowest free port of the configured range"
    )
    width: Width = 1280
    height: Height = 720


class PipelineUpdate(Request):
    name: Name | None = None
    camera_ids: CameraIds | None = None
    model_id: Id | None = None
    batch_size: BatchSize | None = Field(
        default=None, description="null: one frame per camera, or as many as the model takes"
    )
    infer_interval: InferInterval | None = None
    threshold: Threshold | None = None
    tracker_enabled: bool | None = None
    output_rtsp_port: OutputPort | None = None
    width: Width | None = None
    height: Height | None = None

    _no_null = field_validator(
        "name",
        "camera_ids",
        "model_id",
        "infer_interval",
        "threshold",
        "tracker_enabled",
        "output_rtsp_port",
        "width",
        "height",
        mode="before",
    )(reject_null)


class PipelineDisplay(Request):
    """What is left out stays as it is."""

    min_score: Threshold = Field(default=0, description="At least the threshold of the pipeline")
    follow: Follow | None = Field(
        default=None, description="The object that is marked more strongly. null: none"
    )


class PipelineMetrics(BaseModel):
    """All but last_error are null while the pipeline is not running."""

    fps_per_camera: dict[int, float] | None = Field(
        default=None, description="By camera id, average of 10 s. 0 for an offline camera"
    )
    avg_inference_latency_ms: float | None = Field(default=None, description="Average of 10 s")
    frames_dropped: int | None = Field(default=None, description="Since the start")
    pipeline_uptime_seconds: float | None = None
    display_min_score: float | None = Field(
        default=None, description="The preview marks objects from this score on"
    )
    display_follow: Follow | None = Field(
        default=None, description="The object that the preview marks more strongly"
    )
    last_error: str | None


class PipelineResponse(Response):
    camera_ids: list[int]
    model_id: int | None
    missing: list[str] = Field(description="Deleted cameras or model that must be replaced")
    batch_size: int | None = Field(
        description="null: one frame per camera, or as many as the model takes"
    )
    infer_interval: int
    threshold: float
    tracker_enabled: bool
    output_rtsp_port: int
    width: int
    height: int
    state: PipelineState
    last_error: str | None
    started_at: datetime | None
    stopped_at: datetime | None
