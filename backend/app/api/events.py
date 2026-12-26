import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.api.deps import ServicesDep
from app.models.pipeline import Pipeline
from app.schemas.common import PathId

router = APIRouter()

NOT_FOUND = 4404


@router.websocket("/ws/pipelines/{pipeline_id}/events")
async def pipeline_events(socket: WebSocket, pipeline_id: PathId, services: ServicesDep) -> None:
    """Sends each DetectionEvent as JSON. A stop or restart of the pipeline does not end it."""

    def exists() -> bool:
        with Session(services.engine) as db:
            return db.get(Pipeline, pipeline_id) is not None

    if not await asyncio.to_thread(exists):
        await socket.accept()  # only an accepted connection can be closed with a reason
        await socket.close(NOT_FOUND, f"Pipeline {pipeline_id} does not exist.")
        return
    with services.live.listen(pipeline_id) as events:
        await socket.accept()  # listening already, so nothing is missed from here on

        async def send() -> None:
            while True:
                await socket.send_text(await events.get())

        async def wait_for_the_end() -> None:
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass

        tasks = {asyncio.create_task(send()), asyncio.create_task(wait_for_the_end())}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(result, WebSocketDisconnect):
                raise result
