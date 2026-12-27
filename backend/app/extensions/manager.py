"""Loads the installed extensions and calls them. A broken one never stops Nightglass."""

import asyncio
import contextlib
import logging
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path

from fastapi import APIRouter
from fastapi.routing import APIRoute
from prometheus_client.core import Metric
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.errors import NightglassError, Unavailable
from app.extensions import INTERFACE, Context, Extension, Kind
from app.extensions.migrations import is_current, upgrade
from app.schemas.runtime import DetectionEvent

GROUP = "nightglass.extensions"
SCRIPT = "extension.js"
PREFIX = "/api/v1/"
START_SECONDS = 60.0
STOP_SECONDS = 8.0  # Compose waits for 10
RETRY_SECONDS = 5.0
_NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
_TAKEN = {"backend", "camera", "extension", "pipeline"}  # nightglass_<name>_ is used for metrics
_SEE_LOG = "The log has the details."

logger = logging.getLogger(__name__)


class State(StrEnum):
    STARTING = "starting"
    ACTIVE = "active"
    FAILED = "failed"


class _Refused(Exception):
    """An extension that cannot be used. The text is for the administrator."""


@dataclass
class Loaded:
    name: str
    version: str | None = None
    extension: Extension | None = None  # None: it could not be loaded
    state: State = State.STARTING
    problem: str | None = None
    routers: tuple[APIRouter, ...] = ()
    errors: Counter[str] = field(default_factory=Counter)  # by the part that failed
    told: dict[str, float] = field(default_factory=dict)

    def fail(self, problem: str, *, trace: bool = False) -> None:
        self.state, self.problem = State.FAILED, problem
        logger.error(
            "Extension '%s' is not used: %s", self.name, problem, exc_info=trace, extra=self.log
        )

    def count_error(self, part: str) -> None:
        """Logged at most once a minute, as events come many times a second."""
        self.errors[part] += 1
        now = time.monotonic()
        if now - self.told.get(part, -60) >= 60:
            self.told[part] = now
            logger.exception("Extension '%s' failed in %s", self.name, part, extra=self.log)

    def refuse_unless_active(self) -> None:
        if self.state is not State.ACTIVE:
            raise Unavailable(
                "extension_unavailable", f"The extension '{self.name}' is {self.state}."
            )

    @property
    def log(self) -> dict[str, str]:
        return {"extension": self.name}

    @property
    def files(self) -> Path | None:
        return self.extension.dashboard if self.extension else None


class Extensions:
    def __init__(self, found: Iterable[EntryPoint | type[Extension]] | None = None) -> None:
        """Without `found`: what is installed in the environment of the backend."""
        self.all: list[Loaded] = []
        if found is None:
            found = sorted(entry_points(group=GROUP), key=lambda each: each.name)
        for each in found:
            self.all.append(self._load(each))

    # ---- Loading

    def _load(self, found: EntryPoint | type[Extension]) -> Loaded:
        loaded = Loaded(str(getattr(found, "name", "unnamed")))
        try:
            kind = found.load() if isinstance(found, EntryPoint) else found
            self._check(kind)
            loaded.name, loaded.version = kind.name, str(kind.version)
            loaded.extension = kind()
        except _Refused as error:
            loaded.fail(str(error))
        except (Exception, SystemExit):
            loaded.fail(f"It could not be loaded. {_SEE_LOG}", trace=True)
        return loaded

    def _check(self, kind: object) -> None:
        if not (isinstance(kind, type) and issubclass(kind, Extension)):
            raise _Refused("Its entry point does not name an Extension.")
        wanted = getattr(kind, "interface", None)
        if wanted != INTERFACE:
            raise _Refused(
                f"It was made for extension interface {wanted}, "
                f"but this version of Nightglass has {INTERFACE}."
            )
        name = getattr(kind, "name", None)
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in _TAKEN:
            raise _Refused("Its name is not allowed.")
        if getattr(kind, "version", None) is None:
            raise _Refused("It has no version.")
        if any(each.name == name and each.extension for each in self.all):
            raise _Refused("Another extension has the same name.")

    def prepare_routes(self, taken: set[str]) -> None:
        """Ask for the routes. `taken` are the first parts of paths that Nightglass uses itself."""
        for each in self._usable():
            try:
                routers = tuple(each.extension.routers()) if each.extension else ()
                parts = {_first_part(route) for router in routers for route in router.routes}
                if used := parts & taken:
                    raise _Refused(f"It wants addresses that are in use: {', '.join(used)}.")
            except _Refused as error:
                each.fail(str(error))
            except (Exception, SystemExit):
                each.fail(f"Its routes could not be read. {_SEE_LOG}", trace=True)
            else:
                taken |= parts
                each.routers = routers

    def _usable(self) -> list[Loaded]:
        return [each for each in self.all if each.extension and each.state is not State.FAILED]

    # ---- Tables

    def migrate(self, engine: Engine) -> None:
        for each in self._usable():
            assert each.extension is not None  # noqa: S101 - _usable checked it
            if each.extension.migrations is None:
                continue
            try:
                with engine.begin() as connection:
                    upgrade(connection, each.name, each.extension.migrations)
            except (Exception, SystemExit):
                # The transaction undid all of it. The backend sees that the tables are old.
                each.fail(f"Its tables could not be brought up to date. {_SEE_LOG}", trace=True)
            else:
                logger.info("The tables of an extension are up to date", extra=each.log)

    # ---- Start and stop

    async def run(self, context: Context, retry_seconds: float = RETRY_SECONDS) -> None:
        """Start all, each on its own, so that a slow one holds up nothing."""
        await asyncio.gather(
            *(self._start(each, context, retry_seconds) for each in self._usable())
        )

    async def _start(self, each: Loaded, context: Context, retry_seconds: float) -> None:
        extension = each.extension
        assert extension is not None  # noqa: S101 - _usable checked it

        def start() -> None:
            if extension.migrations is not None:
                with context.engine.connect() as connection:
                    if not is_current(connection, each.name, extension.migrations):
                        raise _Refused("Its tables are not up to date. See the log of 'migrate'.")
            extension.start(context)

        while True:
            try:
                await _in_thread(start, START_SECONDS)
            except OperationalError:
                # After a restart of the computer the database can be later than the backend.
                logger.info("Extension '%s' waits for the database", each.name, extra=each.log)
                await asyncio.sleep(retry_seconds)
            except _Refused as error:
                return each.fail(str(error))
            except TimeoutError:
                return each.fail(f"It did not start within {START_SECONDS:.0f} seconds.")
            except (Exception, SystemExit):
                return each.fail(f"It could not start. {_SEE_LOG}", trace=True)
            else:
                each.state = State.ACTIVE
                logger.info("Extension '%s' is active", each.name, extra=each.log)
                return None

    async def stop(self) -> None:
        await asyncio.gather(*(self._stop(each) for each in self._active()))

    async def _stop(self, each: Loaded) -> None:
        assert each.extension is not None  # noqa: S101 - _active checked it
        try:
            await _in_thread(each.extension.stop, STOP_SECONDS)
        except (Exception, SystemExit):
            each.count_error("stop")

    def _active(self) -> Iterator[Loaded]:
        return (each for each in self.all if each.extension and each.state is State.ACTIVE)

    # ---- What happens in Nightglass

    def on_event(self, run_id: int, event: DetectionEvent) -> None:
        for each in self._active():
            try:
                each.extension.on_event(run_id, event)  # type: ignore[union-attr]
            except Exception:
                each.count_error("on_event")

    def before_delete(self, db: Session, kind: Kind, item_id: int, name: str) -> None:
        self._refuse_while_starting()
        for each in self._active():
            with _named(each, "before_delete"):
                each.extension.before_delete(db, kind, item_id, name)  # type: ignore[union-attr]

    def pipeline_changed(self, db: Session, pipeline_id: int, fields: frozenset[str]) -> None:
        if not fields:
            return
        self._refuse_while_starting()
        for each in self._active():
            with _named(each, "pipeline_changed"):
                each.extension.pipeline_changed(db, pipeline_id, fields)  # type: ignore[union-attr]

    def after_change(self) -> None:
        for each in self._active():
            try:
                each.extension.after_change()  # type: ignore[union-attr]
            except Exception:  # the change is made already
                each.count_error("after_change")

    def metrics(self, db: Session) -> list[Metric]:
        found: list[Metric] = []
        for each in self._active():
            try:
                metrics = [*each.extension.metrics(db)]  # type: ignore[union-attr]
                if not all(m.name.startswith(f"nightglass_{each.name}_") for m in metrics):
                    raise ValueError("a metric has a name that does not belong to the extension")
                found += metrics
            except Exception:
                each.count_error("metrics")
            finally:
                db.rollback()  # a failed query must not break the next one
        return found

    def _refuse_while_starting(self) -> None:
        """It could not say no, or would miss the change. This takes seconds."""
        for each in self.all:
            if each.state is State.STARTING:
                each.refuse_unless_active()


class _named:
    """The change is not made when an extension fails here, so say in the log which one it was."""

    def __init__(self, loaded: Loaded, part: str) -> None:
        self._loaded, self._part = loaded, part

    def __enter__(self) -> None:
        pass

    def __exit__(self, kind: type[BaseException] | None, *_: object) -> None:
        if kind and not issubclass(kind, NightglassError):
            self._loaded.count_error(self._part)


def _first_part(route: object) -> str:
    # Others, like mounted apps, would not get the checks that Nightglass adds to its routes.
    if not isinstance(route, APIRoute):
        raise _Refused("It has a route that is not a normal API route.")
    if not route.path.startswith(PREFIX):
        raise _Refused(f"It wants an address outside {PREFIX}.")
    part = route.path.removeprefix(PREFIX).split("/")[0]
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", part):
        raise _Refused("It wants an address that begins with a variable part.")
    return part


async def _in_thread(work: Callable[[], None], seconds: float) -> None:
    """Unlike asyncio.to_thread, one that hangs does not hold up the end of the process."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[None] = loop.create_future()

    def finish(error: BaseException | None) -> None:
        if done.done():
            return
        if error is None:
            done.set_result(None)
        elif isinstance(error, Exception):
            done.set_exception(error)
        else:
            done.set_exception(RuntimeError(f"ended with {error!r}"))

    def run() -> None:
        failed: BaseException | None = None
        try:
            work()
        except BaseException as error:
            failed = error
        with contextlib.suppress(RuntimeError):  # the loop has ended meanwhile
            loop.call_soon_threadsafe(finish, failed)

    threading.Thread(target=run, daemon=True).start()
    await asyncio.wait_for(done, seconds)
