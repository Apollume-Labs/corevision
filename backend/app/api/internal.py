"""For the video runtime. Only served on a port that Compose does not publish."""

import asyncio

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.deps import ServicesDep
from app.core.errors import TooLarge
from app.schemas.runtime import DetectionsMessage, Reports
from app.services.runtime_sync import record

router = APIRouter(prefix="/internal", include_in_schema=False)

MAX_BODY = 2 * 1024 * 1024  # as agreed in docs/adr/0003


@router.post("/runtime/reports", status_code=204)
async def receive_reports(request: Request, services: ServicesDep) -> None:
    reports = await _read(request)
    live = services.live
    changed = []
    for message in reports.messages:
        if isinstance(message, DetectionsMessage):
            if live.add_event(message.run_id, message.event):
                services.extensions.on_event(message.run_id, message.event)
        elif live.update(message.status):
            changed.append(message.status)
    if changed:
        await asyncio.to_thread(record, services.engine, live, changed)


async def _read(request: Request) -> Reports:
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > MAX_BODY:
            raise TooLarge("request_too_large", "The reports are larger than 2 MiB.")
    try:
        return Reports.model_validate_json(bytes(body))
    except ValidationError as error:
        details = [{**e, "loc": ("body", *e["loc"])} for e in error.errors()]
        raise RequestValidationError(details) from None
