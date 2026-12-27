"""A small extension that uses each part of the interface once: it keeps notes about cameras."""

import threading
from collections.abc import Iterable, Sequence
from pathlib import Path

from fastapi import APIRouter
from prometheus_client.core import GaugeMetricFamily, Metric
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.extensions import Context, Extension, Kind
from app.extensions.api import Conflict, DbDep
from app.schemas.runtime import DetectionEvent

HERE = Path(__file__).parent


class Note(BaseModel):
    camera_id: int
    note: str
    keep: bool = False


class Notes(Extension):
    name = "notes"
    version = "1.0"
    interface = 1
    migrations = HERE / "migrations"
    dashboard = HERE / "dashboard"

    def __init__(self) -> None:
        self.events: list[tuple[int, DetectionEvent]] = []
        self.changes: list[tuple[int, frozenset[str]]] = []
        self.reloads = 0
        self.context: Context | None = None
        self.stopped = threading.Event()

    def routers(self) -> Sequence[APIRouter]:
        router = APIRouter(prefix="/api/v1/notes")

        @router.get("")
        def list_notes(db: DbDep) -> list[Note]:
            rows = db.execute(text("SELECT camera_id, note, keep FROM notes_notes ORDER BY id"))
            return [Note(**row) for row in rows.mappings()]

        @router.post("", status_code=201)
        def add_note(note: Note, db: DbDep) -> Note:
            db.execute(
                text("INSERT INTO notes_notes (camera_id, note, keep) VALUES (:c, :n, :k)"),
                {"c": note.camera_id, "n": note.note, "k": note.keep},
            )
            db.commit()
            return note

        return [router]

    def start(self, context: Context) -> None:
        self.context = context

    def stop(self) -> None:
        self.stopped.set()

    def on_event(self, run_id: int, event: DetectionEvent) -> None:
        self.events.append((run_id, event))

    def before_delete(self, db: Session, kind: Kind, item_id: int, name: str) -> None:
        kept = text("SELECT count(*) FROM notes_notes WHERE keep AND camera_id = :id")
        if kind == "camera" and db.scalar(kept, {"id": item_id}):
            raise Conflict("camera_has_notes", f"Camera '{name}' has notes to keep.")

    def pipeline_changed(self, db: Session, pipeline_id: int, fields: frozenset[str]) -> None:
        self.changes.append((pipeline_id, fields))

    def after_change(self) -> None:
        self.reloads += 1

    def metrics(self, db: Session) -> Iterable[Metric]:
        yield GaugeMetricFamily("nightglass_notes_events", "Seen", value=len(self.events))
