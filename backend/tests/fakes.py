"""Stand-ins for the three things outside the API: cameras, Triton and the video runtime."""

from collections.abc import Callable
from typing import Any, Literal

from app.core.errors import Unavailable
from app.infrastructure.camera_checker import CheckResult
from app.infrastructure.runtime_client import PipelineSpec, RuntimeFailed
from app.models.camera import CameraStatus
from app.models.model import ModelStatus
from app.schemas.runtime import RunStatus
from app.services.login import Credential, Identity

ONLINE = CheckResult(CameraStatus.ONLINE)
OFFLINE = CheckResult(CameraStatus.OFFLINE, "The connection was refused.")


SCOPES: dict[str, Literal["all", "read", "control"]] = {
    "test": "all",
    "read": "read",
    "control": "control",
}


class FakeChecker:
    def __init__(self) -> None:
        self.result = ONLINE
        self.checked: list[str] = []
        self.before_answer: Callable[[str], object] = lambda _: None

    def check(self, url: str) -> CheckResult:
        self.checked.append(url)
        self.before_answer(url)
        return self.result


class FakeTriton:
    def __init__(self) -> None:
        self.up = True
        self.calls = 0
        self.before_answer: Callable[[], object] = lambda: None
        self.models = {("detector", "1"): ModelStatus.AVAILABLE}
        self.classes: int | None = None

    def is_live(self) -> bool:
        return self.up

    def server_info(self) -> dict[str, str]:
        if not self.up:
            raise Unavailable("triton_unavailable", "Triton is not reachable.")
        return {"server_name": "triton", "server_version": "0"}

    def model_statuses(self) -> dict[tuple[str, str], ModelStatus]:
        self.calls += 1
        self.before_answer()
        self.server_info()
        return self.models

    def class_count(self, name: str, version: str) -> int | None:
        assert self.models[name, version] is ModelStatus.AVAILABLE
        return self.classes


class FakeRuntime:
    def __init__(self) -> None:
        self.started: list[PipelineSpec] = []
        self.stopped: list[int] = []
        self.stopped_runs: list[int] = []
        self.error: Exception | None = None
        self.listed: list[RunStatus] = []
        self.displays: list[tuple[int, int, dict[str, Any]]] = []
        self.label_files: dict[str | None, list[str]] = {None: ["person", "bicycle"]}
        self.labels_asked: list[str | None] = []
        self.before_labels: Callable[[], object] = lambda: None

    def start(self, spec: PipelineSpec) -> None:
        self.started.append(spec)
        if self.error:
            raise self.error

    def set_display(self, pipeline_id: int, run_id: int, changes: dict[str, Any]) -> None:
        if self.error:
            raise self.error
        self.displays.append((pipeline_id, run_id, changes))

    def labels(self, file: str | None) -> list[str]:
        self.labels_asked.append(file)
        self.before_labels()
        if self.error:
            raise self.error
        if file not in self.label_files:
            raise RuntimeFailed("The labels file is not a file in the labels folder.")
        return self.label_files[file]

    def pipelines(self) -> list[RunStatus]:
        if self.error:
            raise self.error
        return self.listed

    def stop(self, pipeline_id: int, run_id: int) -> None:
        self.stopped.append(pipeline_id)
        self.stopped_runs.append(run_id)
        if self.error:
            raise self.error


class FakeLogin:
    """Lets the secrets "test", "read" and "control" in, as a token and as a session."""

    def __init__(self) -> None:
        self.has_account = True
        self.ended: set[Credential] = set()

    def known(self, credential: Credential) -> Identity | None:
        return None

    def check(self, credential: Credential, *, used: bool = True) -> Identity | None:
        for secret, scope in SCOPES.items():
            if (
                credential == Credential.of(credential.kind, secret)
                and credential not in self.ended
            ):
                return Identity(credential, 1, scope)
        return None

    def is_set_up(self) -> bool:
        return self.has_account
