import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.engine import make_url

from app import __version__
from app.api import dashboard, events, health, internal, metrics
from app.api.dashboard import Dashboard
from app.api.deps import Services
from app.api.errors import ErrorResponse, add_error_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.origin import OriginMiddleware
from app.api.v1 import cameras, models, pipelines
from app.core.config import Settings, load_settings
from app.core.logging import configure_logging
from app.infrastructure.camera_checker import CameraChecker, RtspCameraChecker
from app.infrastructure.database import make_engine
from app.infrastructure.runtime_client import HttpRuntimeClient, RuntimeClient
from app.infrastructure.triton_client import Triton, TritonClient
from app.services.class_names import ClassNames
from app.services.live import Live
from app.services.runtime_sync import POLL_SECONDS, Reconciler


def create_app(
    settings: Settings | None = None,
    *,
    checker: CameraChecker | None = None,
    triton: Triton | None = None,
    runtime: RuntimeClient | None = None,
    poll_seconds: float = POLL_SECONDS,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level, sql=settings.sql_echo)
    engine = make_engine(settings)
    runtime = runtime or HttpRuntimeClient(str(settings.runtime_url))
    live = Live()
    reconciler = Reconciler(engine, runtime, live)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(reconciler.run(poll_seconds))
        yield
        task.cancel()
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
            settings.camera_check_timeout_seconds,
            settings.camera_allowed_networks,
            own_hosts=_own_hosts(settings),
        ),
        triton=triton or TritonClient(settings.triton_url, settings.triton_timeout_seconds),
        runtime=runtime,
        live=live,
        class_names=ClassNames(runtime, live),
    )
    add_error_handlers(app)
    app.add_middleware(
        OriginMiddleware, hosts=settings.allowed_hosts, origins=settings.allowed_origins
    )
    app.add_middleware(RequestContextMiddleware)  # added last, so it runs first
    # The routers hold their full prefix, so that the log can show it.
    for router in (
        health.router,
        metrics.router,
        dashboard.router,
        cameras.router,
        models.router,
        pipelines.router,
        events.router,
        internal.router,
    ):
        app.include_router(router)
    app.router.routes.append(Dashboard(settings))
    return app


def _own_hosts(settings: Settings) -> tuple[str, ...]:
    """Services of the stack itself: never cameras. The checker recognises the backend by itself."""
    database = make_url(settings.database_url.get_secret_value()).host
    hosts = (database, settings.triton_host, settings.runtime_url.host)
    return tuple(host for host in hosts if host)
