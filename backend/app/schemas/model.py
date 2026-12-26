from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.models.model import ModelStatus
from app.schemas.common import Name, Request, Response

# A relative path without "..": it will be opened below the model folder.
RelativePath = Annotated[
    str, StringConstraints(max_length=255, pattern=r"^[\w-][\w.-]*(/[\w-][\w.-]*)*$")
]


class ModelCreate(Request):
    name: Name
    triton_model_name: Annotated[
        str, StringConstraints(max_length=255, pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")
    ] = Field(description="Folder name in the Triton model repository")
    triton_model_version: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,17}$")] = "1"
    task: Literal["detector"] = "detector"
    labels_file: RelativePath | None = None
    input_shape: (
        Annotated[str, StringConstraints(pattern=r"^[1-9]\d{0,4}x[1-9]\d{0,4}$")] | None
    ) = Field(default=None, examples=["640x640"])
    parser_type: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,50}$")] | None = Field(
        default=None, examples=["yolo"]
    )


class ModelResponse(Response):
    triton_model_name: str
    triton_model_version: str
    task: str
    labels_file: str | None
    input_shape: str | None
    parser_type: str | None
    status: ModelStatus = Field(description="Whether Triton can serve the model right now")
