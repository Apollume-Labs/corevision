"""For the video runtime. Only served on a port that Compose does not publish."""

import asyncio

from fastapi import APIRouter

from app.api.deps import ServicesDep
from app.schemas.runtime import DetectionsMessage, Reports
from app.services.runtime_sync import record

router = APIRouter(prefix="/internal", include_in_schema=False)


@router.post("/runtime/reports", status_code=204)
async def receive_reports(reports: Reports, services: ServicesDep) -> None:
    live = services.live
    changed = []
    for message in reports.messages:
        if isinstance(message, DetectionsMessage):
            live.add_event(message.run_id, message.event)
        elif live.update(message.status):
            changed.append(message.status)
    if changed:
        await asyncio.to_thread(record, services.engine, live, changed)
