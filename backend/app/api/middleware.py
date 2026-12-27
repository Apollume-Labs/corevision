"""Request id, one log line per request, and the last resort for unexpected errors."""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response
from app.core.logging import request_id_var

HEADER = "X-Request-ID"
_SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        supplied = Headers(scope=scope).get(HEADER, "")
        request_id = supplied if _SAFE_ID.fullmatch(supplied) else uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 0

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)[HEADER] = request_id
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                logger.exception("Unexpected error")
                if status:
                    raise  # the answer has already begun
                response = error_response(
                    500, "internal_error", "Something went wrong. The log has the details."
                )
                await response(scope, receive, send_with_id)
        finally:
            # The route, not the address: a wrong address can hold anything, also a password.
            path = getattr(scope.get("route"), "path", "(unknown)")
            # Programs ask for these all the time.
            quiet = path in ("/health/live", "/metrics", "/internal/runtime/reports")
            level = logging.DEBUG if quiet and status < 400 else logging.INFO
            logger.log(
                level,
                "Request",
                extra={
                    "client": (scope.get("client") or (None,))[0],
                    "method": scope["method"],
                    "path": path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)
