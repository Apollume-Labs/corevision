from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api import health
from app.api.deps import Services
from app.api.errors import ErrorResponse, add_error_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.v1 import cameras, models, pipelines
from app.core.config import Settings, load_settings
from app.core.logging import configure_logging
from app.infrastructure.camera_checker import CameraChecker, RtspCameraChecker
from app.infrastructure.database import make_engine
from app.infrastructure.runtime_client import NoRuntime, RuntimeClient
from app.infrastructure.triton_client import Triton, TritonClient


def create_app(
    settings: Settings | None = None,
    *,
    checker: CameraChecker | None = None,
    triton: Triton | None = None,
    runtime: RuntimeClient | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level, sql=settings.sql_echo)
    engine = make_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(
        title="Nightglass API",
        description="Cameras, models and pipelines for real-time AI on live video.",
        version=__version__,
        lifespan=lifespan,
        responses={"4XX": {"model": ErrorResponse}, "5XX": {"model": ErrorResponse}},
    )
    app.state.services = Services(
        settings=settings,
        engine=engine,
        checker=checker
        or RtspCameraChecker(
            settings.camera_check_timeout_seconds, settings.camera_allowed_networks
        ),
        triton=triton or TritonClient(settings.triton_url, settings.triton_timeout_seconds),
        runtime=runtime or NoRuntime(),
    )
    add_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)
    for router in (cameras.router, models.router, pipelines.router):
        app.include_router(router, prefix="/api/v1")
    return app
