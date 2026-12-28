"""The interface for extensions, see docs/adr/0005-extensions.md.

An extension is an installed Python package with an entry point in the group `corevision.extensions`
that names a subclass of Extension. It may use what this module and app.extensions.api offer, and
nothing else of CoreVision. It runs with all rights of the backend: this is no sandbox.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal

from fastapi import APIRouter
from prometheus_client.core import Metric
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.schemas.runtime import DetectionEvent

# Raised by every change that an existing extension does not survive.
INTERFACE = 1

Kind = Literal["camera", "pipeline"]


@dataclass(frozen=True)
class Context:
    """What a started extension is connected to."""

    engine: Engine
    own_hosts: tuple[str, ...]  # other services of the stack


class Extension:
    """Everything except the first three is optional."""

    name: ClassVar[str]  # small letters, digits and _
    version: ClassVar[str]
    interface: ClassVar[int]  # the number it was written for, not INTERFACE itself

    migrations: ClassVar[Path | None] = None  # a folder with `versions` in it
    dashboard: ClassVar[Path | None] = None  # a folder with `extension.js` in it

    def routers(self) -> Sequence[APIRouter]:
        """With their full prefix below /api/v1/, not nested. The part after it must be free.
        Called once, before `start`. What starts something belongs there."""
        return ()

    def start(self, context: Context) -> None:
        """In a thread of its own, when the tables are up to date. Must return."""

    def stop(self) -> None:
        """Only after a start that worked, also when that took too long. Has 8 seconds."""

    def on_event(self, run_id: int, event: DetectionEvent) -> None:
        """In the event loop, for each event of a current run. Only put it aside here:
        what waits here holds up all of CoreVision."""

    def before_delete(self, db: Session, kind: Kind, item_id: int, name: str) -> None:
        """In the transaction that deletes. Raise Conflict to refuse. Do not commit, and do not
        wait for anything: no other change can be made meanwhile. Also called when `start`
        failed, so use only `db` here."""

    def pipeline_changed(self, db: Session, pipeline_id: int, fields: frozenset[str]) -> None:
        """In the transaction that changes these fields of a pipeline. The same rules."""

    def after_change(self) -> None:
        """A camera or pipeline was changed or deleted: read again what is kept in memory.
        Also called once after the start."""

    def metrics(self, db: Session) -> Iterable[Metric]:
        """Names begin with corevision_<name>_. Has 2 seconds."""
        return ()
