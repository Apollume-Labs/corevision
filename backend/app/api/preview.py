"""The live picture, passed on from MediaMTX, which knows nothing of logins (docs/adr/0006)."""

import asyncio
import contextlib
import logging
import re
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urljoin
from weakref import WeakValueDictionary

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from app.api.deps import ServicesDep
from app.api.login import CHECK_SECONDS, Checker, IdentityDep
from app.core.errors import BadGateway, NotFound, TooLarge, TooMany
from app.models.pipeline import Pipeline
from app.schemas.common import PathId
from app.services.login import Credential, Identity

router = APIRouter(prefix="/preview/{pipeline_id}", include_in_schema=False)

MAX_OFFER = 64 * 1024
MOST_VIEWERS, MOST_OWN_VIEWERS = 200, 20  # connections, all and of one login
MOST_ANSWERS, MOST_OWN_ANSWERS = 80, 20  # requests to MediaMTX that are not over yet
STILL_THERE_SECONDS = 2.0  # MediaMTX answers this at once
ROOM_SECONDS = 5.0  # to end connections above the limit, with the wait for others who do the same
ANSWER_SECONDS = 60.0  # also for who reads slowly, or not at all
_ID = re.compile(r"[A-Za-z0-9_-]{8,100}")
_FILE = re.compile(r"[A-Za-z0-9_-]{1,100}\.(m3u8|mp4|m4s|ts)")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Viewer:
    pipeline_id: int
    address: str  # of its connection in MediaMTX
    credential: Credential


class Previews:
    """Connections to MediaMTX, and which login each of them belongs to."""

    def __init__(self, webrtc_url: str, hls_url: str, login: Checker) -> None:
        self._webrtc, self._hls = webrtc_url.rstrip("/"), hls_url.rstrip("/")
        self._login = login
        self._viewers: dict[str, _Viewer] = {}
        self._answers: dict[asyncio.Timeout, Credential] = {}
        # Only as long as somebody holds or awaits one of them.
        self._making_room: WeakValueDictionary[Credential, asyncio.Lock] = WeakValueDictionary()
        # The second only ends connections. So nothing that others do can stand in the way of that.
        # HLS holds an answer back until there is something new. So no proxy is used.
        self.http, self.ending_http = (
            httpx.AsyncClient(timeout=20, trust_env=False, cookies=_no_cookies()) for _ in range(2)
        )

    def whep(self, port: int) -> str:
        return f"{self._webrtc}/live/{port}/whep"

    def hls(self, port: int, file: str) -> str:
        return f"{self._hls}/live/{port}/{file}"

    @contextlib.asynccontextmanager
    async def answering(self, credential: Credential) -> AsyncIterator[None]:
        """Ends what is inside with a TimeoutError, after a while or with the login."""
        own = sum(each == credential for each in self._answers.values())
        if own >= MOST_OWN_ANSWERS or len(self._answers) >= MOST_ANSWERS:
            raise TooMany(
                "too_many_previews", "Too many previews are open. Close some.", retry_after=5
            )
        async with asyncio.timeout(ANSWER_SECONDS) as limit:
            self._answers[limit] = credential
            try:
                yield
            finally:
                del self._answers[limit]

    async def add(self, pipeline_id: int, address: str, credential: Credential) -> str:
        """Returns the name of the connection. Only inside `answering`."""
        name = address.rsplit("/", 1)[-1]
        if not _ID.fullmatch(name):
            raise BadGateway("preview_unavailable", "The media service gave an unknown answer.")
        self._viewers[name] = _Viewer(pipeline_id, address, credential)
        lock = self._making_room.setdefault(credential, asyncio.Lock())
        try:
            async with asyncio.timeout(ROOM_SECONDS), lock:
                await self._make_room(credential)
        except (TimeoutError, httpx.HTTPError):
            # The new one stays in the list, so it is ended later. The browser never hears of it.
            raise BadGateway("preview_unavailable", "The media service does not answer.") from None
        return name

    async def _make_room(self, credential: Credential) -> None:
        """Ends connections until there are not too many."""
        asked = set()
        while whose := self._has_too_many(credential):
            if whose not in asked:
                asked.add(whose)
                await self._forget_ended(whose)
                continue
            oldest = next(n for n, viewer in self._viewers.items() if viewer.credential == whose)
            await self.end(oldest)
            if oldest in self._viewers:
                raise BadGateway("preview_unavailable", "The media service ends no connection.")

    def _has_too_many(self, credential: Credential) -> Credential | None:
        """The login that has to give up a connection, if there are too many."""
        open_ = Counter(viewer.credential for viewer in self._viewers.values())
        if open_[credential] > MOST_OWN_VIEWERS:
            return credential
        return open_.most_common(1)[0][0] if len(self._viewers) > MOST_VIEWERS else None

    async def _forget_ended(self, credential: Credential) -> None:
        """A page that was closed or loaded again does not say so, but MediaMTX notices."""
        own = [name for name, viewer in self._viewers.items() if viewer.credential == credential]
        there = await asyncio.gather(*(self._is_there(self._viewers[name].address) for name in own))
        for name, is_there in zip(own, there, strict=True):
            if not is_there:
                self._viewers.pop(name, None)

    async def _is_there(self, address: str) -> bool:
        """Sends no new candidates, which changes nothing. Only 404 means that it has ended."""
        kind = {"Content-Type": "application/trickle-ice-sdpfrag"}
        try:
            async with asyncio.timeout(STILL_THERE_SECONDS):
                answer = await self.http.patch(address, headers=kind)
        except (TimeoutError, httpx.HTTPError):
            return True
        return answer.status_code != 404

    def address(self, pipeline_id: int, name: str) -> str:
        viewer = self._viewers.get(name)
        if viewer is None or viewer.pipeline_id != pipeline_id:
            raise NotFound("preview_not_found", "This connection does not exist.")
        return viewer.address

    async def end(self, name: str) -> None:
        viewer = self._viewers.get(name)
        if viewer is None:
            return
        # 404: it has ended by itself. On an error it stays here and is tried again.
        answer = await self.ending_http.delete(viewer.address)
        if answer.is_success or answer.status_code == 404:
            self._viewers.pop(name, None)

    async def run(self) -> None:
        """Nobody goes on watching after their login has ended."""
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            in_use = {viewer.credential for viewer in self._viewers.values()}
            for credential in in_use | {*self._answers.values()}:
                try:
                    # Watching alone is no use: an entry here can be of a browser that was closed.
                    if await run_in_threadpool(self._login.check, credential, used=False) is None:
                        await self._end_all(credential)
                except (SQLAlchemyError, httpx.HTTPError):
                    logger.warning("A preview could not be checked. It is tried again.")
                    break

    async def _end_all(self, credential: Credential) -> None:
        for limit, whose in [*self._answers.items()]:
            if whose == credential and not limit.expired():
                limit.reschedule(asyncio.get_running_loop().time())
        for name, viewer in [*self._viewers.items()]:
            if viewer.credential == credential:
                await self.end(name)

    async def close(self) -> None:
        """After a restart nobody would know them. The dashboard connects again by itself."""
        with contextlib.suppress(httpx.HTTPError, TimeoutError):
            async with asyncio.timeout(3):
                for name in [*self._viewers]:
                    await self.end(name)
        await self.http.aclose()
        await self.ending_http.aclose()


def _no_cookies() -> CookieJar:
    """They would be shared by everybody who watches."""
    return CookieJar(DefaultCookiePolicy(allowed_domains=[]))


def _port(services: ServicesDep, pipeline_id: int) -> int:
    with Session(services.engine) as db:
        port = db.scalar(select(Pipeline.output_rtsp_port).where(Pipeline.id == pipeline_id))
    if port is None:
        raise NotFound("pipeline_not_found", f"Pipeline {pipeline_id} does not exist.")
    return port


async def _send(
    previews: Previews, method: str, address: str, request: Request, *, stream: bool = False
) -> httpx.Response:
    """Only inside `answering`."""
    headers = {k: v for k in ("content-type", "if-match") if (v := request.headers.get(k))}
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > MAX_OFFER:
            raise TooLarge("request_too_large", "The offer is larger than 64 KiB.")
    try:
        asked = previews.http.build_request(method, address, content=body or None, headers=headers)
        return await previews.http.send(asked, stream=stream)
    except httpx.HTTPError:
        raise BadGateway("preview_unavailable", "The media service does not answer.") from None


async def _ask(
    previews: Previews, method: str, address: str, request: Request, identity: Identity
) -> httpx.Response:
    try:
        async with previews.answering(identity.credential):
            return await _send(previews, method, address, request)
    except TimeoutError:
        raise BadGateway("preview_unavailable", "The media service does not answer.") from None


@router.post("/whep")
async def offer(
    pipeline_id: PathId, request: Request, services: ServicesDep, identity: IdentityDep
) -> Response:
    address = services.previews.whep(await run_in_threadpool(_port, services, pipeline_id))
    headers = {}
    try:
        async with services.previews.answering(identity.credential):
            answer = await _send(services.previews, "POST", address, request)
            if answer.status_code == 201:
                place = urljoin(address, answer.headers.get("location", ""))
                if not place.startswith(f"{address}/"):
                    raise BadGateway(
                        "preview_unavailable", "The media service gave an unknown answer."
                    )
                name = await services.previews.add(pipeline_id, place, identity.credential)
                headers["Location"] = f"/preview/{pipeline_id}/whep/{name}"
    except TimeoutError:
        raise BadGateway("preview_unavailable", "The media service does not answer.") from None
    return _passed_on(answer, headers)


@router.patch("/whep/{name}")
async def more_candidates(
    pipeline_id: PathId,
    name: str,
    request: Request,
    services: ServicesDep,
    identity: IdentityDep,
) -> Response:
    address = services.previews.address(pipeline_id, name)
    return _passed_on(await _ask(services.previews, "PATCH", address, request, identity))


@router.delete("/whep/{name}", status_code=204)
async def leave(pipeline_id: PathId, name: str, services: ServicesDep) -> None:
    services.previews.address(pipeline_id, name)
    try:
        await services.previews.end(name)
    except httpx.HTTPError:
        raise BadGateway("preview_unavailable", "The media service does not answer.") from None


@router.get("/{file}")
async def hls_file(
    pipeline_id: PathId,
    file: str,
    request: Request,
    services: ServicesDep,
    identity: IdentityDep,
) -> Response:
    if not _FILE.fullmatch(file):
        raise NotFound("not_found", "Not Found")
    port = await run_in_threadpool(_port, services, pipeline_id)
    query = [request.url.query] if request.url.query else []
    if file == "index.m3u8":
        # Otherwise MediaMTX answers with a redirect to this, to try a cookie. Without the cookie it
        # writes its session into the addresses in the playlist, so each viewer has their own.
        query.append("cookieCheck=1")
    address = services.previews.hls(port, file) + ("?" + "&".join(query) if query else "")
    return _Passing(services.previews, address, request, identity.credential)


class _Passing(Response):
    """An answer of MediaMTX, passed on while it arrives."""

    def __init__(
        self, previews: Previews, address: str, request: Request, credential: Credential
    ) -> None:
        super().__init__()
        self._previews, self._address = previews, address
        self._request, self._credential = request, credential

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with self._previews.answering(self._credential):
                answer = await _send(
                    self._previews, "GET", self._address, self._request, stream=True
                )
                try:
                    passed = StreamingResponse(
                        answer.aiter_bytes(), answer.status_code, _headers(answer)
                    )
                    await passed(scope, receive, send)
                finally:
                    await answer.aclose()
        except (TimeoutError, httpx.HTTPError):
            # The server closes a connection whose answer is not complete.
            logger.warning("A part of a preview was not sent to its end")


def _headers(answer: httpx.Response) -> dict[str, str]:
    kind = answer.headers.get("content-type", "application/octet-stream")
    return {"Content-Type": kind, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _passed_on(answer: httpx.Response, more: dict[str, str] | None = None) -> Response:
    return Response(answer.content, answer.status_code, _headers(answer) | (more or {}))
