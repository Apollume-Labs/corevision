import asyncio
from contextlib import suppress
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.api.deps import ServicesDep
from app.models.pipeline import Pipeline
from app.schemas.common import PathId

router = APIRouter()

NOT_FOUND = 4404


@router.websocket("/ws/pipelines/{pipeline_id}/events")
async def pipeline_events(socket: WebSocket, pipeline_id: PathId, services: ServicesDep) -> None:
    """Sends each DetectionEvent of the current run as JSON.

    Closed with 4001 when a new run starts, because track ids start again: connect again then.
    Closed with 4404 when the pipeline does not exist.
    """

    def exists() -> bool:
        with Session(services.engine) as db:
            return db.get(Pipeline, pipeline_id) is not None

    if not await asyncio.to_thread(exists):
        await socket.accept()  # only an accepted connection can be closed with a reason
        await socket.close(NOT_FOUND, f"Pipeline {pipeline_id} does not exist.")
        return
    with services.live.listen(pipeline_id) as listener:
        await socket.accept()  # listening already, so nothing is missed from here on

        async def send() -> None:
            with suppress(WebSocketDisconnect):
                while True:
                    await socket.send_text(await listener.events.get())

        async def wait_for_client() -> None:
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass

        async with asyncio.TaskGroup() as group:
            client = [group.create_task(send()), group.create_task(wait_for_client())]
            waiting: set[asyncio.Future[Any]] = {*client, listener.ended}
            await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            client_is_there = not any(task.done() for task in client)
            for task in client:
                task.cancel()
        if client_is_there:
            await socket.close(*listener.ended.result())
