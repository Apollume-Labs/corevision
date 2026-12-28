from datetime import datetime
from typing import Annotated

from fastapi import Path, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# PostgreSQL text cannot hold NUL, and other control characters have no place in names.
_NO_CONTROL = r"^[^\x00-\x1f\x7f]*$"

Id = Annotated[int, Field(ge=1, le=2**31 - 1)]
PathId = Annotated[int, Path(ge=1, le=2**31 - 1)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=_NO_CONTROL),
]
Text = Annotated[str, StringConstraints(max_length=255, pattern=_NO_CONTROL)]

Limit = Annotated[int, Query(ge=1, le=500, description="Most items to return")]
Offset = Annotated[int, Query(ge=0, le=2**31 - 1, description="Items to skip, in order of id")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


def reject_null(value: object) -> object:
    """For PATCH: a field may be left out, but null is not a value it can have."""
    if value is None:
        raise ValueError("must not be null")
    return value


class Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_at: datetime
    updated_at: datetime | None


class Follow(Request):
    """One object, by the number that it has in the events."""

    camera_id: Annotated[int, Field(ge=1, le=2**31 - 1)]
    track_id: Annotated[int, Field(ge=0, le=2**63 - 1)]
