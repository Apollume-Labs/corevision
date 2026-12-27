from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import Depends
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from app.core.config import Settings
from app.extensions.manager import Extensions
from app.infrastructure.camera_checker import CameraChecker
from app.infrastructure.runtime_client import RuntimeClient
from app.infrastructure.triton_client import Triton
from app.services.camera_service import CameraService
from app.services.class_names import ClassNames
from app.services.live import Live
from app.services.login import Login
from app.services.model_service import ModelService
from app.services.pipeline_service import PipelineService

if TYPE_CHECKING:
    from app.api.preview import Previews


@dataclass(frozen=True)
class Services:
    """What one running app is connected to. Built in app.main."""

    settings: Settings
    engine: Engine
    checker: CameraChecker
    triton: Triton
    runtime: RuntimeClient
    live: Live
    class_names: ClassNames
    extensions: Extensions
    login: Login
    previews: "Previews"


async def get_services(connection: HTTPConnection) -> Services:
    return cast(Services, connection.app.state.services)


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_login(services: ServicesDep) -> Login:
    return services.login


LoginDep = Annotated[Login, Depends(get_login)]


def get_db(services: ServicesDep) -> Iterator[Session]:
    with Session(services.engine) as db:
        yield db


DbDep = Annotated[Session, Depends(get_db)]


def camera_service(db: DbDep, services: ServicesDep) -> CameraService:
    return CameraService(db, services.checker, services.extensions)


def model_service(db: DbDep, services: ServicesDep) -> ModelService:
    return ModelService(db, services.triton, services.class_names)


def pipeline_service(db: DbDep, services: ServicesDep) -> PipelineService:
    return PipelineService(
        db, services.runtime, services.settings, services.live, services.extensions
    )


Cameras = Annotated[CameraService, Depends(camera_service)]
Models = Annotated[ModelService, Depends(model_service)]
Pipelines = Annotated[PipelineService, Depends(pipeline_service)]
