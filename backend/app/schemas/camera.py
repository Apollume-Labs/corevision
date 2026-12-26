from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, Field, field_serializer, field_validator

from app.core.camera_url import mask_url, parse_camera_url
from app.models.camera import CameraStatus
from app.schemas.common import Name, Request, Response, Text, reject_null


def _check_rtsp_url(url: str) -> str:
    parse_camera_url(url)
    return url


RtspUrl = Annotated[
    str,
    Field(max_length=2048, examples=["rtsp://user:password@192.168.1.10:554/stream1"]),
    AfterValidator(_check_rtsp_url),
]


class CameraCreate(Request):
    name: Name
    rtsp_url: RtspUrl
    enabled: bool = True
    tags: Text | None = Field(default=None, description="Comma-separated tags")


class CameraUpdate(Request):
    name: Name | None = None
    rtsp_url: RtspUrl | None = Field(
        default=None, description="With *** as password, the stored password is kept"
    )
    enabled: bool | None = None
    tags: Text | None = None

    _no_null = field_validator("name", "rtsp_url", "enabled", mode="before")(reject_null)


class CameraResponse(Response):
    rtsp_url: str = Field(description="The password is replaced by ***")
    enabled: bool
    tags: str | None
    status: CameraStatus = Field(description="Result of the last connection check")
    status_reason: str | None
    checked_at: datetime | None

    @field_serializer("rtsp_url")
    def _mask(self, url: str) -> str:
        return mask_url(url)
