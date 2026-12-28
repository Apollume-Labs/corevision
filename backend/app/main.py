import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.api import events, health, internal, metrics, preview
from app.api.dashboard import Dashboard
from app.api.deps import Services
from app.api.errors import ErrorResponse, add_error_handlers
from app.api.login import Checker, LoginMiddleware
from app.api.middleware import RequestContextMiddleware
from app.api.origin import OriginMiddleware
from app.api.preview import Previews
from app.api.v1 import cameras, extensions, login, models, pipelines
from app.core.config import Settings, load_settings
from app.core.logging import configure_logging
from app.extensions import Context
from app.extensions.manager import PREFIX, Extensions
from app.infrastructure.camera_checker import CameraChecker, RtspCameraChecker
from app.infrastructure.database import make_engine
from app.infrastructure.runtime_client import HttpRuntimeClient, RuntimeClient
from app.infrastructure.triton_client import Triton, TritonClient
from app.services.class_names import ClassNames
from app.services.live import Live
from app.services.login import Login
from app.services.login import logger as login_logger
from app.services.runtime_sync import POLL_SECONDS, Reconciler

logger = logging.getLogger(__name__)

# They hold their full prefix, so that the log can show it.
ROUTERS = (
    health.router,
    metrics.router,
    login.router,
    cameras.router,
    models.router,
    pipelines.router,
    extensions.router,
    events.router,
    preview.router,
    internal.router,
)


def create_app(
    settings: Settings | None = None,
    *,
    checker: CameraChecker | None = None,
    triton: Triton | None = None,
    runtime: RuntimeClient | None = None,
    installed: Extensions | None = None,
    checks_login: Checker | None = None,
    poll_seconds: float = POLL_SECONDS,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level, sql=settings.sql_echo)
    engine = make_engine(settings)
    runtime = runtime or HttpRuntimeClient(str(settings.runtime_url))
    live = Live()
    reconciler = Reconciler(engine, runtime, live)
    installed = installed or Extensions()
    accounts = Login(engine)
    checks_login = checks_login or accounts
    previews = Previews(str(settings.media_webrtc_url), str(settings.media_hls_url), checks_login)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        context = Context(engine=engine, own_hosts=_own_hosts(settings))
        tasks = [
            asyncio.create_task(reconciler.run(poll_seconds)),
            asyncio.create_task(installed.run(context)),
            asyncio.create_task(previews.run()),
            asyncio.create_task(_show_setup_code(accounts)),
        ]
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(previews.close(), installed.stop())  # together: time is short here
        engine.dispose()

    app = FastAPI(
        title="CoreVision API",
        description="Cameras, models and pipelines for real-time AI on live video.",
        version=__version__,
        lifespan=lifespan,
        # They load scripts from another site, which could then do everything the user can.
        docs_url=None,
        redoc_url=None,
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
        extensions=installed,
        login=accounts,
        previews=previews,
    )
    add_error_handlers(app)
    app.add_middleware(LoginMiddleware, login=checks_login)
    app.add_middleware(
        OriginMiddleware, hosts=settings.allowed_hosts, origins=settings.allowed_origins
    )
    app.add_middleware(RequestContextMiddleware)  # added last, so it runs first
    for router in ROUTERS:
        app.include_router(router)
    _add_extensions(app, installed)
    app.router.routes.append(Dashboard())
    return app


def _add_extensions(app: FastAPI, installed: Extensions) -> None:
    paths = [route.path for each in ROUTERS for route in each.routes if isinstance(route, APIRoute)]
    installed.prepare_routes({p.removeprefix(PREFIX).split("/")[0] for p in paths if PREFIX in p})
    for each in installed.all:
        for router in each.routers:
            app.include_router(router, dependencies=[Depends(each.refuse_unless_active)])
        if each.files:
            app.router.routes.append(Dashboard(each.files, path=f"/extensions/{each.name}"))


async def _show_setup_code(accounts: Login) -> None:
    """Only while there is no account. The database can be later than the backend."""
    while True:
        try:
            code = await asyncio.to_thread(accounts.new_setup_code)
            break
        except SQLAlchemyError:
            await asyncio.sleep(5)
    if code is not None:
        login_logger.warning(  # this one writes at every LOG_LEVEL
            "There is no account yet. Open the dashboard and enter this setup code: %s", code
        )


def _own_hosts(settings: Settings) -> tuple[str, ...]:
    """Services of the stack itself: never cameras. The checker recognises the backend by itself."""
    database = make_url(settings.database_url.get_secret_value()).host
    hosts = (database, settings.triton_host, settings.runtime_url.host)
    return tuple(host for host in hosts if host)
