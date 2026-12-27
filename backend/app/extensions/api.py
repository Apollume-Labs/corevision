"""What an extension may use of Nightglass, besides app.extensions."""

from app.api.deps import DbDep, ServicesDep
from app.core.errors import Conflict, Invalid, NotFound, Unavailable
from app.core.redact import MASK
from app.infrastructure.addresses import (
    Address,
    OwnServices,
    Slots,
    TooEarly,
    TooManyLookUps,
    is_this_machine,
    look_up,
)
from app.infrastructure.cloud_metadata import is_cloud_metadata
from app.infrastructure.database import lock_configuration, violated_constraint
from app.models.camera import Camera
from app.models.pipeline import Pipeline, PipelineCamera, PipelineState
from app.schemas.common import Id, Limit, Name, Offset, PathId, Request, Response, reject_null
from app.schemas.pipeline import Threshold
from app.schemas.runtime import Detection, DetectionEvent
from app.services.class_names import ClassNames
from app.services.live import Live

__all__ = [
    "MASK",
    "Address",
    "Camera",
    "ClassNames",
    "Conflict",
    "DbDep",
    "Detection",
    "DetectionEvent",
    "Id",
    "Invalid",
    "Limit",
    "Live",
    "Name",
    "NotFound",
    "Offset",
    "OwnServices",
    "PathId",
    "Pipeline",
    "PipelineCamera",
    "PipelineState",
    "Request",
    "Response",
    "ServicesDep",
    "Slots",
    "Threshold",
    "TooEarly",
    "TooManyLookUps",
    "Unavailable",
    "is_cloud_metadata",
    "is_this_machine",
    "lock_configuration",
    "look_up",
    "reject_null",
    "violated_constraint",
]
