"""Refuse requests that a foreign web page makes through the user's browser.

There is no login, so a page on the internet could otherwise use the API of anyone who visits it:
by sending requests to localhost, or by pointing its own name at 127.0.0.1 (DNS rebinding).
"""

from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.errors import error_response

# Always allowed: the container health check uses them, and a foreign page cannot send them.
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
# Only the video runtime uses this port. It serves /internal and nothing else, and no other port
# serves /internal.
INTERNAL_PORT = 8001


class OriginMiddleware:
    def __init__(self, app: ASGIApp, hosts: tuple[str, ...], origins: tuple[str, ...]) -> None:
        self.app = app
        self._hosts = {host.lower() for host in hosts} | LOOPBACK
        self._origins = {origin.lower().rstrip("/") for origin in origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        internal = scope["path"].startswith("/internal/")
        if internal != ((scope.get("server") or ("", 0))[1] == INTERNAL_PORT):
            await _refuse(scope, receive, send, 404, "not_found", "Not Found")
            return
        if internal:  # browsers cannot reach it
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        host = headers.get("host", "").lower()
        origin = headers.get("origin")
        if _host_name(host) not in self._hosts:
            refusal = (400, "host_not_allowed", "This host name is not in ALLOWED_HOSTS.")
        elif origin is not None and not self._is_allowed(origin.lower(), host):
            refusal = (403, "origin_not_allowed", "This web page is not in ALLOWED_ORIGINS.")
        else:
            await self.app(scope, receive, send)
            return
        await _refuse(scope, receive, send, *refusal)

    def _is_allowed(self, origin: str, host: str) -> bool:
        # The scheme is not compared: a proxy may add TLS in front of the API.
        return origin in self._origins or origin in (f"http://{host}", f"https://{host}")


async def _refuse(
    scope: Scope, receive: Receive, send: Send, status: int, code: str, message: str
) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
    else:
        await error_response(status, code, message)(scope, receive, send)


def _host_name(host: str) -> str | None:
    try:
        return urlsplit(f"//{host}").hostname
    except ValueError:
        return None
