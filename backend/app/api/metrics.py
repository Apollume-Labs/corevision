from collections.abc import Iterable

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import select

from app.api.deps import DbDep, ServicesDep
from app.extensions.manager import Extensions, State
from app.models.pipeline import Pipeline, PipelineState
from app.services.live import Live

router = APIRouter()


@router.get("/metrics", tags=["health"], response_class=Response)
def prometheus(db: DbDep, services: ServicesDep) -> Response:
    """All pipelines, in the text format of Prometheus. Pipelines and cameras appear by id."""
    states = {row.id: row.state for row in db.execute(select(Pipeline.id, Pipeline.state))}
    registry = CollectorRegistry()
    registry.register(_Pipelines(states, services.live))
    db.rollback()  # gives the connection back while the extensions are asked
    of_extensions = services.extensions.metrics(services.engine)
    registry.register(_Extensions(services.extensions))
    return Response(generate_latest(registry) + of_extensions, media_type=CONTENT_TYPE_LATEST)


class _Extensions(Collector):
    def __init__(self, extensions: Extensions) -> None:
        self._extensions = extensions

    def collect(self) -> Iterable[Metric]:
        active = GaugeMetricFamily(
            "corevision_extension_active", "0: installed, but not used", labels=["extension"]
        )
        errors = CounterMetricFamily(
            "corevision_extension_errors", "Since the start", labels=["extension", "part"]
        )
        used = {each.name for each in self._extensions.all if each.state is State.ACTIVE}
        for name in sorted({each.name for each in self._extensions.all}):  # two can have one name
            active.add_metric([name], float(name in used))
        for each in self._extensions.all:
            for part, number in each.errors.items():
                errors.add_metric([each.name, part], number)
        return [active, errors]


class _Pipelines(Collector):
    def __init__(self, states: dict[int, PipelineState], live: Live) -> None:
        self._states = states
        self._live = live

    def collect(self) -> Iterable[Metric]:
        by_pipeline = ["pipeline_id"]
        state = GaugeMetricFamily(
            "corevision_pipeline_state", "1 for the current state", labels=[*by_pipeline, "state"]
        )
        fps = GaugeMetricFamily(
            "corevision_camera_fps",
            "Frames per second through detection, average of 10 s",
            labels=[*by_pipeline, "camera_id"],
        )
        latency = GaugeMetricFamily(
            "corevision_pipeline_inference_latency_seconds",
            "Average of 10 s, with the way to Triton and back",
            labels=by_pipeline,
        )
        dropped = CounterMetricFamily(
            "corevision_pipeline_frames_dropped", "Since the start of the run", labels=by_pipeline
        )
        uptime = GaugeMetricFamily(
            "corevision_pipeline_uptime_seconds", "Since the start of the run", labels=by_pipeline
        )
        for pipeline_id, current in sorted(self._states.items()):
            name = str(pipeline_id)
            for each in PipelineState:
                state.add_metric([name, each.value], float(each is current))
            run = self._live.running(pipeline_id) if current is PipelineState.RUNNING else None
            if run is None:
                continue
            for camera in run.cameras:
                fps.add_metric([name, str(camera.camera_id)], camera.fps or 0)
            if run.metrics.avg_inference_latency_ms is not None:
                latency.add_metric([name], run.metrics.avg_inference_latency_ms / 1000)
            dropped.add_metric([name], run.metrics.frames_dropped)
            uptime.add_metric([name], run.metrics.pipeline_uptime_seconds or 0)
        return [state, fps, latency, dropped, uptime]
