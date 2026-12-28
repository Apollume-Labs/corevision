"""The internal HTTP API. It has no login, so its port must not be published."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from corevision_runtime.config import Config
from corevision_runtime.contract import Display, Id, Refused, Start, Stop
from corevision_runtime.deepstream.engine import DeepStreamEngine
from corevision_runtime.logs import configure_logging
from corevision_runtime.reports import Outbox, http_post, send_reports
from corevision_runtime.supervisor import Supervisor

MAX_BODY = 256 * 1024  # 64 cameras with the longest addresses fit


class LimitBody:
    """Reads a request completely, up to a limit, before the app sees it."""

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        body = b""
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > self.limit:
                error = {"code": "request_too_large", "message": "The request is too large."}
                await JSONResponse(error, 413)(scope, receive, send)
                return
        sent = False

        async def replay() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


def create_app(supervisor: Supervisor, report_url: str = "") -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        sender = None
        if report_url:
            sender = asyncio.create_task(
                send_reports(supervisor.outbox, supervisor.instance, http_post(report_url))
            )
        yield
        await supervisor.close()
        if sender:
            await asyncio.sleep(0.3)  # time to send the last states
            sender.cancel()

    app = FastAPI(title="CoreVision runtime", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(LimitBody)

    @app.exception_handler(Refused)
    async def refused(_request: Request, error: Refused) -> JSONResponse:
        return JSONResponse(error.body(), error.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, error: RequestValidationError) -> JSONResponse:
        # Not FastAPI's own answer: that repeats the input, which can hold a camera password.
        problems = [
            f"{'.'.join(str(part) for part in problem['loc'][1:])}: {problem['msg']}"
            for problem in error.errors()[:5]
        ]
        return JSONResponse({"code": "invalid_request", "message": "; ".join(problems)}, 422)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "runtime_instance": supervisor.instance,
            "engine": supervisor.engine.name,
        }

    @app.get("/v1/labels")
    def labels(file: Annotated[str | None, Query(max_length=255)] = None) -> dict[str, list[str]]:
        return {"classes": supervisor.engine.classes(file)}

    @app.get("/v1/pipelines")
    async def index() -> dict[str, object]:
        return {"runtime_instance": supervisor.instance, "pipelines": supervisor.list()}

    @app.post("/v1/pipelines", status_code=202)
    async def start(body: Start) -> dict[str, object]:
        return await supervisor.start(body)

    @app.post("/v1/pipelines/{pipeline_id}/stop")
    async def stop(pipeline_id: Annotated[Id, Path()], body: Stop) -> dict[str, object]:
        return await supervisor.stop(pipeline_id, body.run_id)

    @app.post("/v1/pipelines/{pipeline_id}/display")
    async def display(pipeline_id: Annotated[Id, Path()], body: Display) -> dict[str, object]:
        return supervisor.display(pipeline_id, body.run_id, body.changes())

    return app


def create_deepstream_app() -> FastAPI:
    config = Config.from_env()
    configure_logging(config.log_level)
    engine = DeepStreamEngine(config.triton_url, config.templates, config.labels)
    return create_app(Supervisor(engine, Outbox()), config.report_url)
