from fastapi import APIRouter

from app.api.deps import Pipelines
from app.models.pipeline import Pipeline
from app.schemas.common import Limit, Offset, PathId
from app.schemas.pipeline import (
    PipelineCreate,
    PipelineDisplay,
    PipelineMetrics,
    PipelineResponse,
    PipelineUpdate,
)
from app.schemas.runtime import DetectionEvent

router = APIRouter(prefix="/api/v1/pipelines", tags=["pipelines"])


@router.post("", response_model=PipelineResponse, status_code=201)
def create_pipeline(data: PipelineCreate, pipelines: Pipelines) -> Pipeline:
    return pipelines.create(data)


@router.get("", response_model=list[PipelineResponse])
def list_pipelines(pipelines: Pipelines, limit: Limit = 100, offset: Offset = 0) -> list[Pipeline]:
    return pipelines.list_all(limit, offset)


@router.get("/{pipeline_id}", response_model=PipelineResponse)
def get_pipeline(pipeline_id: PathId, pipelines: Pipelines) -> Pipeline:
    return pipelines.get(pipeline_id)


@router.patch("/{pipeline_id}", response_model=PipelineResponse)
def update_pipeline(pipeline_id: PathId, data: PipelineUpdate, pipelines: Pipelines) -> Pipeline:
    """409 while the pipeline is active."""
    return pipelines.update(pipeline_id, data)


@router.delete("/{pipeline_id}", status_code=204)
def delete_pipeline(pipeline_id: PathId, pipelines: Pipelines) -> None:
    """409 while the pipeline is active."""
    pipelines.delete(pipeline_id)


@router.post("/{pipeline_id}/start", response_model=PipelineResponse)
def start_pipeline(pipeline_id: PathId, pipelines: Pipelines) -> Pipeline:
    """Returns with state STARTING. 503 when the video runtime cannot be reached."""
    return pipelines.start(pipeline_id)


@router.post("/{pipeline_id}/stop", response_model=PipelineResponse)
def stop_pipeline(pipeline_id: PathId, pipelines: Pipelines) -> Pipeline:
    return pipelines.stop(pipeline_id)


@router.post("/{pipeline_id}/restart", response_model=PipelineResponse)
def restart_pipeline(pipeline_id: PathId, pipelines: Pipelines) -> Pipeline:
    """Stop if active, then start with the same settings."""
    return pipelines.restart(pipeline_id)


@router.get("/{pipeline_id}/detections/latest")
def latest_detections(pipeline_id: PathId, pipelines: Pipelines) -> list[DetectionEvent]:
    """The last event of each camera in the latest run. Live: /ws/pipelines/{pipeline_id}/events"""
    return pipelines.latest_events(pipeline_id)


@router.get("/{pipeline_id}/metrics")
def pipeline_metrics(pipeline_id: PathId, pipelines: Pipelines) -> PipelineMetrics:
    return pipelines.metrics(pipeline_id)


@router.put("/{pipeline_id}/display")
def set_display(
    pipeline_id: PathId, data: PipelineDisplay, pipelines: Pipelines
) -> PipelineDisplay:
    """Which boxes the preview shows, for everyone who watches it, until the pipeline stops.

    Events are not affected. 409 while the pipeline is not running.
    """
    pipelines.set_display(pipeline_id, data.min_score)
    return data
