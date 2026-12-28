"""What the video runtime tells the backend, see docs/adr/0003. Unknown fields are ignored."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.pipeline import PipelineState
from app.schemas.common import Follow

Id = Annotated[int, Field(ge=1, le=2**31 - 1)]  # what the database can hold


class CameraState(BaseModel):
    camera_id: Id
    online: bool
    reason: str | None = None
    fps: float | None = None
    frames_dropped: int = 0


class RunMetrics(BaseModel):
    avg_inference_latency_ms: float | None = None
    frames_dropped: int = 0
    pipeline_uptime_seconds: float | None = None


class RunStatus(BaseModel):
    pipeline_id: Id
    run_id: Id
    state: PipelineState
    last_error: str | None = None
    cameras: list[CameraState] = []
    display_min_score: float | None = None
    display_follow: Follow | None = None
    metrics: RunMetrics = RunMetrics()

    def tells_about(self, camera: CameraState) -> bool:
        """Without a running pipeline "offline" only means something with a reason."""
        return self.state is PipelineState.RUNNING or camera.reason is not None


class Labels(BaseModel):
    classes: list[str]


class Listing(BaseModel):
    pipelines: list[RunStatus]


class Detection(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)

    xyxy: tuple[float, float, float, float] = Field(
        description="Left, top, right, bottom, in pixels of the camera's own frame"
    )
    score: float
    class_name: str = Field(alias="class")
    track_id: int | None = Field(default=None, description="null without a tracker")


class DetectionEvent(BaseModel):
    """What one camera shows in one frame."""

    pipeline_id: Id
    camera_id: Id
    ts: float = Field(description="Unix seconds, taken when detection was done")
    frame_id: int
    frame_width: int
    frame_height: int
    detections: list[Detection]


class StatusMessage(BaseModel):
    type: Literal["status"]
    status: RunStatus


class DetectionsMessage(BaseModel):
    type: Literal["detections"]
    run_id: Id
    event: DetectionEvent


class Reports(BaseModel):
    messages: list[Annotated[StatusMessage | DetectionsMessage, Field(discriminator="type")]] = (
        Field(max_length=500)
    )
