"""The live picture, passed on from MediaMTX, which knows nothing of logins (docs/adr/0006)."""

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import ServicesDep
from app.api.login import CHECK_SECONDS, Checker, IdentityDep
from app.core.errors import BadGateway, NotFound, TooLarge
from app.models.pipeline import Pipeline
from app.schemas.common import PathId
from app.services.login import Credential

router = APIRouter(prefix="/preview/{pipeline_id}", include_in_schema=False)

MAX_OFFER = 64 * 1024
MOST_VIEWERS = 200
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
        # HLS holds an answer back until there is something new. So no proxy is used.
        self.http = httpx.AsyncClient(timeout=20, trust_env=False)

    def whep(self, port: int) -> str:
        return f"{self._webrtc}/live/{port}/whep"

    def hls(self, port: int, file: str) -> str:
        return f"{self._hls}/live/{port}/{file}"

    async def add(self, pipeline_id: int, address: str, credential: Credential) -> str:
        """Returns the name of the connection."""
        name = address.rsplit("/", 1)[-1]
        if not _ID.fullmatch(name):
            raise BadGateway("preview_unavailable", "The media service gave an unknown answer.")
        self._viewers[name] = _Viewer(pipeline_id, address, credential)
        if len(self._viewers) > MOST_VIEWERS:
            with contextlib.suppress(httpx.HTTPError):  # then the next one tries it again
                await self.end(next(iter(self._viewers)))
        return name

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
        answer = await self.http.delete(viewer.address)
        if answer.is_success or answer.status_code == 404:
            self._viewers.pop(name, None)

    async def run(self) -> None:
        """Nobody goes on watching after their login has ended."""
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            for name, viewer in [*self._viewers.items()]:
                try:
                    if await run_in_threadpool(self._login.check, viewer.credential) is None:
                        await self.end(name)
                except (SQLAlchemyError, httpx.HTTPError):
                    logger.warning("A preview could not be checked. It is tried again.")
                    break

    async def close(self) -> None:
        """After a restart nobody would know them. The dashboard connects again by itself."""
        with contextlib.suppress(httpx.HTTPError, TimeoutError):
            async with asyncio.timeout(3):
                for name in [*self._viewers]:
                    await self.end(name)
        await self.http.aclose()


def _port(services: ServicesDep, pipeline_id: int) -> int:
    with Session(services.engine) as db:
        port = db.scalar(select(Pipeline.output_rtsp_port).where(Pipeline.id == pipeline_id))
    if port is None:
        raise NotFound("pipeline_not_found", f"Pipeline {pipeline_id} does not exist.")
    return port


async def _send(
    services: ServicesDep, method: str, address: str, request: Request, *, stream: bool = False
) -> httpx.Response:
    http = services.previews.http
    headers = {k: v for k in ("content-type", "if-match") if (v := request.headers.get(k))}
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > MAX_OFFER:
            raise TooLarge("request_too_large", "The offer is larger than 64 KiB.")
    try:
        asked = http.build_request(method, address, content=body or None, headers=headers)
        return await http.send(asked, stream=stream)
    except httpx.HTTPError:
        raise BadGateway("preview_unavailable", "The media service does not answer.") from None


@router.post("/whep")
async def offer(
    pipeline_id: PathId, request: Request, services: ServicesDep, identity: IdentityDep
) -> Response:
    address = services.previews.whep(await run_in_threadpool(_port, services, pipeline_id))
    answer = await _send(services, "POST", address, request)
    headers = {}
    if answer.status_code == 201:
        connection = urljoin(address, answer.headers.get("location", ""))
        if not connection.startswith(f"{address}/"):
            raise BadGateway("preview_unavailable", "The media service gave an unknown answer.")
        name = await services.previews.add(pipeline_id, connection, identity.credential)
        headers["Location"] = f"/preview/{pipeline_id}/whep/{name}"
    return _passed_on(answer, headers)


@router.patch("/whep/{name}")
async def more_candidates(
    pipeline_id: PathId, name: str, request: Request, services: ServicesDep
) -> Response:
    address = services.previews.address(pipeline_id, name)
    return _passed_on(await _send(services, "PATCH", address, request))


@router.delete("/whep/{name}", status_code=204)
async def leave(pipeline_id: PathId, name: str, services: ServicesDep) -> None:
    services.previews.address(pipeline_id, name)
    try:
        await services.previews.end(name)
    except httpx.HTTPError:
        raise BadGateway("preview_unavailable", "The media service does not answer.") from None


@router.get("/{file}")
async def hls_file(
    pipeline_id: PathId, file: str, request: Request, services: ServicesDep
) -> Response:
    if not _FILE.fullmatch(file):
        raise NotFound("not_found", "Not Found")
    port = await run_in_threadpool(_port, services, pipeline_id)
    query = f"?{request.url.query}" if request.url.query else ""
    address = services.previews.hls(port, file) + query
    answer = await _send(services, "GET", address, request, stream=True)

    async def content() -> AsyncIterator[bytes]:
        try:
            async for part in answer.aiter_bytes():
                yield part
        finally:
            await answer.aclose()

    return StreamingResponse(content(), answer.status_code, _headers(answer))


def _headers(answer: httpx.Response) -> dict[str, str]:
    kind = answer.headers.get("content-type", "application/octet-stream")
    return {"Content-Type": kind, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _passed_on(answer: httpx.Response, more: dict[str, str] | None = None) -> Response:
    return Response(answer.content, answer.status_code, _headers(answer) | (more or {}))
