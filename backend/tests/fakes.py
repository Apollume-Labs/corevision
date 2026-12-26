"""Stand-ins for the three things outside the API: cameras, Triton and the video runtime."""

from app.core.errors import Unavailable
from app.infrastructure.camera_checker import CheckResult
from app.infrastructure.runtime_client import PipelineSpec
from app.models.camera import CameraStatus
from app.models.model import ModelStatus

ONLINE = CheckResult(CameraStatus.ONLINE)
OFFLINE = CheckResult(CameraStatus.OFFLINE, "The connection was refused.")


class FakeChecker:
    def __init__(self) -> None:
        self.result = ONLINE
        self.checked: list[str] = []

    def check(self, url: str) -> CheckResult:
        self.checked.append(url)
        return self.result


class FakeTriton:
    def __init__(self) -> None:
        self.up = True
        self.models = {("detector", "1"): ModelStatus.AVAILABLE}

    def is_live(self) -> bool:
        return self.up

    def server_info(self) -> dict[str, str]:
        if not self.up:
            raise Unavailable("triton_unavailable", "Triton is not reachable.")
        return {"server_name": "triton", "server_version": "0"}

    def model_names(self) -> list[str]:
        self.server_info()
        return [name for name, _ in self.models]

    def model_status(self, name: str, version: str) -> ModelStatus:
        if not self.up:
            return ModelStatus.ERROR
        return self.models.get((name, version), ModelStatus.MISSING)


class FakeRuntime:
    def __init__(self) -> None:
        self.started: list[PipelineSpec] = []
        self.stopped: list[int] = []
        self.error: Exception | None = None

    def start(self, spec: PipelineSpec) -> None:
        self.started.append(spec)
        if self.error:
            raise self.error

    def stop(self, pipeline_id: int) -> None:
        self.stopped.append(pipeline_id)
        if self.error:
            raise self.error
