"""The runtime API of docs/adr/0003: requests, and the reasons to refuse one."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Id = Annotated[int, Field(ge=1, le=2**63 - 1)]
State = Literal["STARTING", "RUNNING", "STOPPING", "STOPPED", "ERROR"]
ACTIVE: frozenset[State] = frozenset({"STARTING", "RUNNING", "STOPPING"})


class Request(BaseModel):
    # The last option keeps camera passwords out of the text of a validation error.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Camera(Request):
    id: Id
    rtsp_url: Annotated[
        str, StringConstraints(max_length=2048, pattern=r"^rtsps?://[^\x00-\x1f\x7f]+$")
    ] = Field(repr=False)


class Model(Request):
    # The patterns also make the values safe inside a quoted string of the engine's config.
    triton_model_name: Annotated[
        str, StringConstraints(max_length=255, pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")
    ]
    triton_model_version: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,17}$")]
    parser_type: Annotated[str, StringConstraints(max_length=50)] | None = None
    labels_file: Annotated[str, StringConstraints(max_length=255)] | None = None
    input_shape: (
        Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,4}x[1-9][0-9]{0,4}$")] | None
    ) = None


class Settings(Request):
    batch_size: int | None = Field(ge=1, le=64)  # None: one per camera, or what the model takes
    infer_interval: int = Field(ge=0, le=300)
    threshold: float = Field(ge=0, le=1, allow_inf_nan=False)
    tracker_enabled: bool
    tracker: Literal["nvdcf", "nvsort", "iou"] = "nvdcf"
    output_rtsp_port: int = Field(ge=1024, le=65535)
    width: int = Field(ge=128, le=7680, multiple_of=2)
    height: int = Field(ge=128, le=4320, multiple_of=2)


class Start(Request):
    pipeline_id: Id
    run_id: Id
    model: Model
    cameras: list[Camera] = Field(min_length=1, max_length=64)
    settings: Settings


class Stop(Request):
    run_id: Id


class Follow(Request):
    """One object, by the number that the tracker gave it."""

    camera_id: Id
    track_id: int = Field(ge=0, le=2**63 - 1)


class Display(Request):
    """What is left out stays as it is."""

    run_id: Id
    min_score: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)
    follow: Follow | None = None

    def changes(self) -> dict[str, object]:
        return self.model_dump(include=self.model_fields_set - {"run_id"})


class Refused(Exception):
    """The request cannot be carried out. The message is safe to show."""

    def __init__(
        self, status: int, code: str, message: str, details: dict[str, int] | None = None
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details

    def body(self) -> dict[str, object]:
        body: dict[str, object] = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return body
