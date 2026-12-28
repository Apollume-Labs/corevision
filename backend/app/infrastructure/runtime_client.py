"""The boundary between the API and whatever decodes video and runs detection."""

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from app.schemas.runtime import Labels, Listing, RunStatus


@dataclass(frozen=True)
class CameraSource:
    id: int
    name: str
    rtsp_url: str = field(repr=False)  # holds the camera password


@dataclass(frozen=True)
class PipelineSpec:
    """Everything the runtime needs to run one pipeline."""

    pipeline_id: int
    run_id: int  # counts the starts of this pipeline
    name: str
    cameras: tuple[CameraSource, ...]
    triton_model_name: str
    triton_model_version: str
    labels_file: str | None
    input_shape: str | None
    parser_type: str | None
    batch_size: int | None  # None: the runtime chooses, see docs/adr/0003
    infer_interval: int
    threshold: float
    tracker_enabled: bool
    output_rtsp_port: int
    width: int
    height: int


class RuntimeUnavailable(Exception):
    """Nobody is there to run a pipeline. The message is shown to users."""


class RuntimeFailed(Exception):
    """The runtime refused or failed. The message is shown to users."""

    def __init__(self, message: str, *, known_run: int = 0) -> None:
        super().__init__(message)
        self.known_run = known_run  # the highest run number the runtime has seen, if it told


class RuntimeClient(Protocol):
    """Raises RuntimeUnavailable or RuntimeFailed. The Reconciler ends whatever a failed call left.

    Every start is a new run with a higher number, and a stop concerns only the run it names. Calls
    for one pipeline can overlap: a new run can start while an older one is still being launched.
    """

    def start(self, spec: PipelineSpec) -> None:
        """Launch the pipeline and return without waiting for video."""

    def stop(self, pipeline_id: int, run_id: int) -> None:
        """Return once nothing of this run is left running. Fine if nothing was."""

    def set_display(self, pipeline_id: int, run_id: int, changes: dict[str, Any]) -> None:
        """What the preview marks until the run ends: `min_score`, `follow` or both."""

    def labels(self, file: str | None) -> list[str]:
        """The class names in a labels file, or the built-in ones without a file."""

    def pipelines(self) -> list[RunStatus]:
        """The latest run of each pipeline since the runtime started."""


class HttpRuntimeClient:
    """Talks to the `runtime` service. Never log what it sends: it holds camera passwords."""

    def __init__(self, url: str) -> None:
        self._http = httpx.Client(base_url=url, trust_env=False)  # so no proxy is used

    def start(self, spec: PipelineSpec) -> None:
        self._call(
            "POST",
            "/v1/pipelines",
            {
                "pipeline_id": spec.pipeline_id,
                "run_id": spec.run_id,
                "model": {
                    "triton_model_name": spec.triton_model_name,
                    "triton_model_version": spec.triton_model_version,
                    "parser_type": spec.parser_type,
                    "labels_file": spec.labels_file,
                    "input_shape": spec.input_shape,
                },
                "cameras": [{"id": c.id, "rtsp_url": c.rtsp_url} for c in spec.cameras],
                "settings": {
                    "batch_size": spec.batch_size,
                    "infer_interval": spec.infer_interval,
                    "threshold": spec.threshold,
                    "tracker_enabled": spec.tracker_enabled,
                    "output_rtsp_port": spec.output_rtsp_port,
                    "width": spec.width,
                    "height": spec.height,
                },
            },
        )

    def stop(self, pipeline_id: int, run_id: int) -> None:
        self._call("POST", f"/v1/pipelines/{pipeline_id}/stop", {"run_id": run_id})

    def set_display(self, pipeline_id: int, run_id: int, changes: dict[str, Any]) -> None:
        body = {"run_id": run_id, **changes}
        self._call("POST", f"/v1/pipelines/{pipeline_id}/display", body)

    def labels(self, file: str | None) -> list[str]:
        query = {} if file is None else {"file": file}
        return self._get(Labels, "/v1/labels", query, timeout=2).classes

    def pipelines(self) -> list[RunStatus]:
        return self._get(Listing, "/v1/pipelines", {}, timeout=5).pipelines

    def _get[T: BaseModel](
        self, answer: type[T], path: str, query: dict[str, str], *, timeout: float
    ) -> T:
        response = self._call("GET", path, query=query, timeout=timeout)
        try:
            return answer.model_validate_json(response.content)
        except ValidationError:
            raise RuntimeFailed("The video runtime gave an unexpected answer.") from None

    def _call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        query: dict[str, str] | None = None,
        timeout: float = 15,
    ) -> httpx.Response:
        # Stopping takes up to 8 s, also when a start has to end an older run first.
        limits = httpx.Timeout(timeout, connect=min(timeout, 3))
        try:
            response = self._http.request(method, path, json=body, params=query, timeout=limits)
        except httpx.TransportError as error:
            raise RuntimeUnavailable(
                "The video runtime cannot be reached. It runs only with the Compose profile 'gpu'."
            ) from error
        if response.is_success:
            return response
        raise _refusal(response)


def _refusal(response: httpx.Response) -> Exception:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("message"), str):
        return RuntimeFailed(f"The video runtime answered with status {response.status_code}.")
    if response.status_code == 503:
        return RuntimeUnavailable(body["message"])
    details = body.get("details")
    known_run = details.get("run_id") if isinstance(details, dict) else None
    return RuntimeFailed(body["message"], known_run=known_run if isinstance(known_run, int) else 0)
