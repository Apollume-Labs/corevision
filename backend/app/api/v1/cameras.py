from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Cameras
from app.models.camera import Camera
from app.schemas.camera import CameraCreate, CameraResponse, CameraUpdate
from app.schemas.common import Limit, Offset, PathId, Text

router = APIRouter(prefix="/api/v1/cameras", tags=["cameras"])


@router.post("", response_model=CameraResponse, status_code=201)
def create_camera(data: CameraCreate, cameras: Cameras) -> Camera:
    """Check the connection and save the camera, also when it is offline."""
    return cameras.create(data)


@router.get("", response_model=list[CameraResponse])
def list_cameras(
    cameras: Cameras,
    enabled: bool | None = None,
    search: Annotated[Text | None, Query(description="Part of the name or tags")] = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> list[Camera]:
    return cameras.list_all(enabled, search, limit, offset)


@router.get("/{camera_id}", response_model=CameraResponse)
def get_camera(camera_id: PathId, cameras: Cameras) -> Camera:
    return cameras.get(camera_id)


@router.patch("/{camera_id}", response_model=CameraResponse)
def update_camera(camera_id: PathId, data: CameraUpdate, cameras: Cameras) -> Camera:
    """A new address is checked. 409 when it would disturb an active pipeline."""
    return cameras.update(camera_id, data)


@router.post("/{camera_id}/check", response_model=CameraResponse)
def check_camera(camera_id: PathId, cameras: Cameras) -> Camera:
    """Check the connection again and store the result."""
    return cameras.check(camera_id)


@router.delete("/{camera_id}", status_code=204)
def delete_camera(camera_id: PathId, cameras: Cameras) -> None:
    """409 while an active pipeline uses the camera."""
    cameras.delete(camera_id)
