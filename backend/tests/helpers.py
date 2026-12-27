from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import get_ident
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.origin import INTERNAL_PORT
from app.core.config import Settings
from app.main import create_app
from app.models.pipeline import Pipeline, PipelineState
from app.services.pipeline_state import begin_run, transition
from tests.fakes import FakeLogin

API = "/api/v1"
BASE_URL = "http://localhost"
AUTH = {"Authorization": "Bearer test"}
REPORTS = f"http://backend:{INTERNAL_PORT}/internal/runtime/reports"


def make_app(settings: Settings, **parts: Any) -> FastAPI:
    """With a login that knows AUTH."""
    return create_app(settings, **{"checks_login": FakeLogin(), **parts})


def add_camera(client: TestClient, name: str = "Gate", **fields: Any) -> dict[str, Any]:
    body = {"name": name, "rtsp_url": "rtsp://192.168.1.10/live", **fields}
    response = client.post(f"{API}/cameras", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def add_model(client: TestClient, name: str = "People") -> dict[str, Any]:
    response = client.post(f"{API}/models", json={"name": name, "triton_model_name": "detector"})
    assert response.status_code == 201, response.text
    return response.json()


def add_pipeline(client: TestClient, name: str = "Entrance", **fields: Any) -> dict[str, Any]:
    if "camera_ids" not in fields:
        fields["camera_ids"] = [add_camera(client, f"{name} camera")["id"]]
    if "model_id" not in fields:
        fields["model_id"] = add_model(client, f"{name} model")["id"]
    response = client.post(f"{API}/pipelines", json={"name": name, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def set_state(engine: Engine, pipeline_id: int, state: PipelineState) -> None:
    """What the runtime reports about the current run, or a state left by an earlier one."""
    with Session(engine) as db:
        if state is PipelineState.STARTING:
            assert begin_run(db, pipeline_id)
        else:
            run_id = db.scalars(select(Pipeline.run_id).where(Pipeline.id == pipeline_id)).one()
            assert transition(db, pipeline_id, run_id, state)
        db.commit()


@contextmanager
def emptied_after_commit(engine: Engine, table: str) -> Iterator[None]:
    """Somebody else empties the table right after the commit that adds or changes a row of it."""
    writers: list[Session] = []
    deleted: list[int] = []

    def flushed(db: Session, _: object) -> None:
        if any(row.__tablename__ == table for row in [*db.new, *db.dirty]):
            writers.append(db)

    def committed(db: Session) -> None:
        # Sessions of the background tasks commit too.
        if db in writers and not deleted:
            with engine.begin() as connection:
                deleted.append(connection.execute(text(f"DELETE FROM {table}")).rowcount)

    event.listen(Session, "after_flush", flushed)
    event.listen(Session, "after_commit", committed)
    try:
        yield
    finally:
        event.remove(Session, "after_flush", flushed)
        event.remove(Session, "after_commit", committed)
    assert deleted == [1]


@contextmanager
def own_connections(engine: Engine) -> Iterator[Callable[[], int]]:
    """How many connections the calling thread holds. The background tasks use the pool too."""
    holders: dict[int, int] = {}

    def taken(_: object, record: object, __: object) -> None:
        holders[id(record)] = get_ident()

    def given_back(_: object, record: object) -> None:
        holders.pop(id(record), None)

    event.listen(engine, "checkout", taken)
    event.listen(engine, "checkin", given_back)
    try:
        yield lambda: [*holders.values()].count(get_ident())
    finally:
        event.remove(engine, "checkout", taken)
        event.remove(engine, "checkin", given_back)


def error_code(response: Any, status: int) -> str:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error", "request_id"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["request_id"] == response.headers["X-Request-ID"]
    return str(body["error"]["code"])


def status_of(pipeline_id: int, run_id: int, state: str, **fields: Any) -> dict[str, Any]:
    """A status message of the runtime, see docs/adr/0003."""
    status = {
        "pipeline_id": pipeline_id,
        "run_id": run_id,
        "state": state,
        "last_error": None,
        "output_rtsp_port": 8601,
        "cameras": [],
        "metrics": {
            "avg_inference_latency_ms": None,
            "frames_dropped": 0,
            "pipeline_uptime_seconds": None,
        },
    }
    return {"type": "status", "status": status | fields}


def report(client: TestClient, *messages: dict[str, Any], expect: int = 204) -> None:
    body = {"runtime_instance": "5b0c", "messages": messages}
    response = client.post(REPORTS, json=body)
    assert response.status_code == expect, response.text
