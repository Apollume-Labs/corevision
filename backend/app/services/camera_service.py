from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Invalid, NotFound
from app.core.redact import MASK, keep_stored_password
from app.infrastructure.camera_checker import CameraChecker, CheckResult
from app.infrastructure.database import lock_configuration, violated_constraint
from app.models.camera import Camera
from app.models.pipeline import Pipeline, PipelineCamera
from app.schemas.camera import CameraCreate, CameraUpdate
from app.services.pipeline_state import refuse_if_in_use


class CameraService:
    def __init__(self, db: Session, checker: CameraChecker) -> None:
        self.db = db
        self.checker = checker

    def create(self, data: CameraCreate) -> Camera:
        if MASK in data.rtsp_url:
            raise _masked_password()
        camera = Camera(**data.model_dump())
        _store_check(camera, self.checker.check(data.rtsp_url))
        self.db.add(camera)
        self._commit(data.name)
        return camera

    def get(self, camera_id: int) -> Camera:
        camera = self.db.get(Camera, camera_id)
        if camera is None:
            raise NotFound("camera_not_found", f"Camera {camera_id} does not exist.")
        return camera

    def list_all(
        self, enabled: bool | None, search: str | None, limit: int, offset: int
    ) -> list[Camera]:
        query = select(Camera).order_by(Camera.id).limit(limit).offset(offset)
        if enabled is not None:
            query = query.where(Camera.enabled == enabled)
        if search:
            query = query.where(
                or_(
                    Camera.name.icontains(search, autoescape=True),
                    Camera.tags.icontains(search, autoescape=True),
                )
            )
        return [*self.db.scalars(query)]

    def update(self, camera_id: int, data: CameraUpdate) -> Camera:
        changes = data.model_dump(exclude_unset=True)
        result: CheckResult | None = None
        if "rtsp_url" in changes:
            stored = self.get(camera_id).rtsp_url
            try:
                changes["rtsp_url"] = keep_stored_password(changes["rtsp_url"], stored)
            except ValueError:
                raise _masked_password() from None
            if changes["rtsp_url"] != stored:
                self._refuse_if_in_use(self.get(camera_id), changes)
                self.db.commit()  # do not hold a connection while waiting for the camera
                result = self.checker.check(changes["rtsp_url"])

        lock_configuration(self.db)
        self.db.expire_all()
        camera = self.get(camera_id)
        self._refuse_if_in_use(camera, changes)
        for field, value in changes.items():
            setattr(camera, field, value)
        if result:
            _store_check(camera, result)
        self._commit(camera.name)
        return camera

    def check(self, camera_id: int) -> Camera:
        """Check the connection again and store the result."""
        url = self.get(camera_id).rtsp_url
        self.db.commit()
        result = self.checker.check(url)
        camera = self.get(camera_id)
        if camera.rtsp_url == url:
            _store_check(camera, result)
            self.db.commit()
        return camera

    def delete(self, camera_id: int) -> None:
        lock_configuration(self.db)
        camera = self.get(camera_id)
        self._refuse_if_in_use(camera)
        for place in self.db.scalars(
            select(PipelineCamera).where(PipelineCamera.camera_id == camera_id)
        ):
            place.camera_id = None
            place.missing_camera = camera.name
        self.db.flush()
        self.db.delete(camera)
        self.db.commit()

    def _refuse_if_in_use(self, camera: Camera, changes: dict[str, Any] | None = None) -> None:
        """Deleting (no `changes`), disabling or moving a camera would break a running pipeline."""
        if changes is not None and all(
            changes.get(field, getattr(camera, field)) == getattr(camera, field)
            for field in ("rtsp_url", "enabled")
        ):
            return
        refuse_if_in_use(
            self.db,
            "camera",
            camera.name,
            Pipeline.places.any(PipelineCamera.camera_id == camera.id),
        )

    def _commit(self, name: str) -> None:
        try:
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            if violated_constraint(error) != "ix_cameras_name":
                raise
            raise Conflict("name_taken", f"A camera named '{name}' already exists.") from None


def _store_check(camera: Camera, result: CheckResult) -> None:
    camera.status = result.status
    camera.status_reason = result.reason
    camera.checked_at = datetime.now(UTC)


def _masked_password() -> Invalid:
    return Invalid(
        "masked_password",
        "The password in rtsp_url is masked. Send the address with the real password. "
        "The stored one is only kept while user, host and port stay the same.",
    )
