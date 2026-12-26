"""The boundary between the API and whatever decodes video and runs detection."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class CameraSource:
    id: int
    name: str
    rtsp_url: str = field(repr=False)  # holds the camera password


@dataclass(frozen=True)
class PipelineSpec:
    """Everything the runtime needs to run one pipeline."""

    pipeline_id: int
    name: str
    cameras: tuple[CameraSource, ...]
    triton_model_name: str
    triton_model_version: str
    labels_file: str | None
    input_shape: str | None
    parser_type: str | None
    batch_size: int
    infer_interval: int
    threshold: float
    tracker_enabled: bool
    output_rtsp_port: int
    width: int
    height: int


class RuntimeUnavailable(Exception):
    """There is nothing that could run a pipeline. The message is shown to users."""


class RuntimeFailed(Exception):
    """The runtime refused or failed. The message is shown to users."""


class RuntimeClient(Protocol):
    """Raises RuntimeUnavailable or RuntimeFailed, and then leaves nothing running.

    Calls for the same pipeline can overlap: implementations put them in order.
    """

    def start(self, spec: PipelineSpec) -> None:
        """Launch the pipeline and return without waiting for video.

        The pipeline stays STARTING. Once a first frame has been processed, or on a later
        failure, the runtime side reports it with `pipeline_state.transition`.
        """

    def stop(self, pipeline_id: int) -> None:
        """Return once nothing of the pipeline is left running. Fine if nothing was."""


class NoRuntime:
    """Used until a video runtime exists: says so instead of pretending."""

    def start(self, spec: PipelineSpec) -> None:
        raise RuntimeUnavailable("No video runtime is installed, so pipelines cannot run yet.")

    def stop(self, pipeline_id: int) -> None:
        raise RuntimeUnavailable("No video runtime is installed.")
