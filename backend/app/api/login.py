"""Nothing answers without a login, except what is named here. See docs/adr/0006-login.md."""

import asyncio
import contextlib
import re
from collections.abc import Callable
from typing import Annotated, Protocol
from urllib.parse import urlsplit

from fastapi import Depends
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response
from app.api.origin import LOOPBACK
from app.core.errors import (
    CoreVisionError,
    Forbidden,
    NotFound,
    TooLarge,
    Unauthorized,
    Unavailable,
)
from app.services.login import Credential, Identity

# A browser only keeps the first one when it came over https, and for exactly this host.
SECURE_COOKIE = "__Host-corevision"
PLAIN_COOKIE = "corevision"
BROWSER = "-browser"  # after either name: proves an earlier login, see Entry
MAX_OPEN_BODY = 16 * 1024
ENDED = 4401  # the login behind a WebSocket is over
CHECK_SECONDS = 5.0

READING = {"GET", "HEAD", "OPTIONS"}
_OPEN = {
    ("GET", "/health"),
    ("GET", "/health/live"),
    ("GET", "/api/v1/session"),
    ("POST", "/api/v1/session"),
    ("POST", "/api/v1/setup"),
}
# The files of the dashboard and of extensions. They hold no data, and the login page needs them.
_FILES = re.compile(r"/|/(index\.html|icon\.svg)|/(js|css|fonts|img|extensions)/.+")
# Only for the administrator in person.
_PERSONAL = re.compile(r"/api/v1/(session|account|tokens)(/.*)?")
_WATCHING = re.compile(r"/preview/.+")  # is not a change, whatever its method


class Checker(Protocol):
    def known(self, credential: Credential) -> Identity | None: ...
    def check(self, credential: Credential, *, used: bool = True) -> Identity | None: ...
    def is_set_up(self) -> bool: ...


class LoginMiddleware:
    def __init__(self, app: ASGIApp, login: Checker) -> None:
        self.app = app
        self._login = login

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # OriginMiddleware has made sure that /internal/ comes from the port that is not published.
        if scope["type"] not in ("http", "websocket") or scope["path"].startswith("/internal/"):
            await self.app(scope, receive, send)
            return
        try:
            identity = await self._admit(HTTPConnection(scope))
        except CoreVisionError as error:
            await _refuse(scope, receive, send, error)
            return
        scope.setdefault("state", {})["identity"] = identity
        if scope["type"] == "websocket" and identity:
            await self._watched(scope, receive, send, identity.credential)
        else:
            await self.app(scope, receive, send)

    async def _admit(self, connection: HTTPConnection) -> Identity | None:
        scope = connection.scope
        path, method = scope["path"], scope.get("method", "WEBSOCKET")
        if any(ord(letter) < 32 or ord(letter) == 127 for letter in path):
            raise NotFound("not_found", "Not Found")  # patterns and routes could disagree on them
        credential = credential_of(connection)
        by_token = credential is not None and credential.kind == "token"
        if method not in READING and not by_token:
            _check_page(connection)
        if (method, path) in _OPEN:
            _check_size(connection)
            return None
        if method in ("GET", "HEAD") and _FILES.fullmatch(path):
            return None
        identity = await self._identify(credential)
        if identity is None:
            if not by_token and not await _ask(self._login.is_set_up):
                raise Unauthorized("setup_required", "There is no account yet.")
            raise Unauthorized("login_required", "Log in first, or send a valid API token.")
        if identity.scope != "all" and _PERSONAL.fullmatch(path):
            raise Forbidden("login_required", "An API token cannot do this. Log in.")
        reads = method in READING or method == "WEBSOCKET" or _WATCHING.fullmatch(path)
        if identity.scope == "read" and not reads:
            raise Forbidden("read_only_token", "This API token can only read.")
        return identity

    async def _identify(self, credential: Credential | None) -> Identity | None:
        if credential is None:
            return None
        return self._login.known(credential) or await _ask(self._login.check, credential)

    async def _watched(
        self, scope: Scope, receive: Receive, send: Send, credential: Credential
    ) -> None:
        """A connection does not outlive its login."""
        is_open = False

        async def noted(message: Message) -> None:
            nonlocal is_open
            is_open = message["type"] != "websocket.close"
            await send(message)

        serving = asyncio.ensure_future(self.app(scope, receive, noted))
        try:
            while not serving.done():
                await asyncio.wait({serving}, timeout=CHECK_SECONDS)
                if serving.done():
                    break
                try:
                    ended = await _ask(self._login.check, credential) is None
                except Unavailable:
                    continue  # without a database nobody can know
                if ended:
                    serving.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await serving
                    if is_open:
                        await send(_CLOSE)
                    return
        finally:
            if not serving.done():
                serving.cancel()
        await serving


_CLOSE = {"type": "websocket.close", "code": ENDED, "reason": "The login has ended."}


def credential_of(connection: HTTPConnection) -> Credential | None:
    """With a token, the cookie does not count."""
    sent = connection.headers.get("authorization")
    if sent is not None:
        kind, _, secret = sent.partition(" ")
        return Credential.of("token", secret.strip() if kind.lower() == "bearer" else "")
    cookies = connection.cookies
    secret = cookies.get(SECURE_COOKIE) or cookies.get(PLAIN_COOKIE) or ""
    return Credential.of("session", secret) if secret else None


def _check_page(connection: HTTPConnection) -> None:
    """The browser adds the cookie to requests of other pages too. A foreign Origin was refused
    already by OriginMiddleware, so here it only has to be there."""
    headers = connection.headers
    if "origin" not in headers and headers.get("sec-fetch-site") != "same-origin":
        raise Forbidden(
            "origin_required", "Only the dashboard can do this. Other programs need an API token."
        )


def _check_size(connection: HTTPConnection) -> None:
    """Strangers cannot fill the memory. The server reads no more than was announced."""
    length = connection.headers.get("content-length", "0")
    if "transfer-encoding" in connection.headers or int(length) > MAX_OPEN_BODY:
        raise TooLarge("request_too_large", "This request is too large.")


def needs_secure_cookie(connection: HTTPConnection) -> bool:
    """Whether the page came over https. Refuses to log in where others could read along."""
    page = connection.headers.get("origin") or f"http://{connection.headers.get('host', '')}"
    address = urlsplit(page)
    if address.scheme == "https":
        return True
    if address.hostname in LOOPBACK:
        return False
    raise Forbidden(
        "https_required",
        "Open CoreVision over https, or on the computer it runs on. "
        "Otherwise others in the network could read the password.",
    )


async def _ask[**P, T](work: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    try:
        return await run_in_threadpool(work, *args, **kwargs)
    except SQLAlchemyError as error:
        raise Unavailable(
            "database_unavailable", "The database is not available. Try again in a moment."
        ) from error


async def _refuse(scope: Scope, receive: Receive, send: Send, error: CoreVisionError) -> None:
    if scope["type"] == "http":
        answer = error_response(
            error.status, error.code, error.message, error.details, error.headers
        )
        await answer(scope, receive, send)
        return
    await receive()  # websocket.connect
    if isinstance(error, Unauthorized):
        await send({"type": "websocket.accept"})  # only then the browser learns the reason
        await send({**_CLOSE, "reason": error.message})
    else:
        code = 1013 if isinstance(error, Unavailable) else 1008
        await send({"type": "websocket.close", "code": code})


def _identity(connection: HTTPConnection) -> Identity:
    identity = connection.scope["state"].get("identity")
    if not isinstance(identity, Identity):
        raise Unauthorized("login_required", "Log in first.")
    return identity


IdentityDep = Annotated[Identity, Depends(_identity)]


def _person(identity: IdentityDep) -> Identity:
    if identity.scope != "all":
        raise Forbidden("login_required", "An API token cannot do this. Log in.")
    return identity


# The administrator, not a token. The middleware asks the same, but only knows the address.
PersonDep = Annotated[Identity, Depends(_person)]
