import re
from datetime import datetime
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, field_serializer, field_validator

from app.core.redact import mask_credentials
from app.models.camera import CameraStatus
from app.schemas.common import Name, Request, Response, Text, reject_null


def _check_rtsp_url(url: str) -> str:
    # Messages must not repeat the URL: it can hold a password.
    if re.search(r'[^\x21-\x7e]|["<>\\]', url):
        raise ValueError("must not contain spaces or special characters; percent-encode them")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("must have a valid host and a port from 1 to 65535") from None
    if parts.scheme not in ("rtsp", "rtsps"):
        raise ValueError("must start with rtsp:// or rtsps://")
    if not host:
        raise ValueError("must contain a host")
    if port == 0:
        raise ValueError("must have a port from 1 to 65535")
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
        return mask_credentials(url)
