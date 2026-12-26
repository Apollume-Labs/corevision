import asyncio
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
            while True:
                await socket.send_text(await listener.events.get())

        async def wait_for_the_end() -> None:
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass

        sender = asyncio.create_task(send())
        receiver = asyncio.create_task(wait_for_the_end())
        waiting: set[asyncio.Future[Any]] = {sender, receiver, listener.ended}
        try:
            await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
        finally:
            sender.cancel()
            receiver.cancel()
            results = await asyncio.gather(sender, receiver, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(result, WebSocketDisconnect):
                raise result
        # Both were still at work, so the client is still there.
        if listener.ended.done() and sender.cancelled() and receiver.cancelled():
            await socket.close(*listener.ended.result())
