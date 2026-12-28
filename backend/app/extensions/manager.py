"""Loads the installed extensions and calls them. A broken one never stops CoreVision."""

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
from functools import partial
from importlib.metadata import Distribution, EntryPoint, distributions
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import Metric
from prometheus_client.registry import Collector
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, CoreVisionError, Unavailable
from app.extensions import INTERFACE, Context, Extension, Kind
from app.extensions.migrations import is_current, upgrade
from app.schemas.runtime import DetectionEvent

GROUP = "corevision.extensions"
SCRIPT = "extension.js"
PREFIX = "/api/v1/"
LOAD_SECONDS = 20.0
MIGRATE_SECONDS = 600.0  # the backend waits for it
START_SECONDS = 60.0
METRICS_SECONDS = 2.0
STOP_SECONDS = 8.0  # Compose waits for 10
RETRY_SECONDS = 5.0
MOST_TRIES = 3  # to start, while the database of CoreVision answers
_NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
_TAKEN = {"backend", "camera", "extension", "pipeline"}  # corevision_<name>_ is used for metrics
_SEE_LOG = "The log has the details."
_SEE_MIGRATE = "See the log of 'migrate'."

logger = logging.getLogger(__name__)


class State(StrEnum):
    STARTING = "starting"
    ACTIVE = "active"
    FAILED = "failed"


class _Refused(Exception):
    """An extension that cannot be used. The text is for the administrator."""


class _TooSlow(Exception):
    """It has not returned in time. Its thread goes on, and nobody waits for it."""


class _DatabaseAnswers(Exception):
    """So an extension that found no database has a problem of its own."""


@dataclass
class Loaded:
    name: str
    version: str | None = None
    extension: Extension | None = None  # None: it could not be loaded
    state: State = State.STARTING
    problem: str | None = None
    has_tables: bool = False  # up to date, so it can say what it keeps in them
    files: Path | None = None
    migrations: Path | None = None
    routers: tuple[APIRouter, ...] = ()
    errors: Counter[str] = field(default_factory=Counter)  # by the part that failed
    told: dict[str, float] = field(default_factory=dict)
    measuring: threading.Lock = field(default_factory=threading.Lock)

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


class Extensions:
    def __init__(self, found: Iterable[EntryPoint | type[Extension]] | None = None) -> None:
        """Without `found`: what is installed in the environment of the backend."""
        self.all: list[Loaded] = []
        for each in self._installed() if found is None else found:
            self.all.append(self._load(each))

    # ---- Loading

    def _installed(self) -> list[EntryPoint]:
        """Package by package, because one with a damaged list must not hide the others."""
        found: list[EntryPoint] = []
        seen: set[str] = set()
        for package in distributions():
            # Python uses the first of a name. Others are leftovers.
            name = re.sub(r"[-_.]+", "-", _name_of(package)).lower()
            if name in seen:
                continue
            seen.add(name)
            try:
                found += package.entry_points.select(group=GROUP)
            except Exception:
                damaged = Loaded(_name_of(package))
                damaged.fail(
                    f"The list of what the package offers is damaged. {_SEE_LOG}", trace=True
                )
                self.all.append(damaged)
        return sorted(found, key=lambda each: each.name)

    def _load(self, found: EntryPoint | type[Extension]) -> Loaded:
        loaded = Loaded(str(getattr(found, "name", "unnamed")))

        def load() -> tuple[str, str, Extension, Path | None, Path | None]:
            kind = found.load() if isinstance(found, EntryPoint) else found
            self._check(kind)
            made = kind()
            files = made.dashboard
            if files is not None and not (files / SCRIPT).is_file():
                raise _Refused(f"Its part of the dashboard has no {SCRIPT}.")
            return kind.name, str(kind.version), made, files, made.migrations

        try:
            name, version, made, files, migrations = _limited(load, LOAD_SECONDS)
            loaded.name, loaded.version, loaded.extension = name, version, made
            loaded.files, loaded.migrations = files, migrations
        except _Refused as error:
            loaded.fail(str(error))
        except _TooSlow:
            loaded.fail(f"It did not load within {LOAD_SECONDS:.0f} seconds.")
        except Exception:
            loaded.fail(f"It could not be loaded. {_SEE_LOG}", trace=True)
        return loaded

    def _check(self, kind: object) -> None:
        if not (isinstance(kind, type) and issubclass(kind, Extension)):
            raise _Refused("Its entry point does not name an Extension.")
        wanted = getattr(kind, "interface", None)
        if wanted != INTERFACE:
            raise _Refused(
                f"It was made for extension interface {wanted}, "
                f"but this version of CoreVision has {INTERFACE}."
            )
        name = getattr(kind, "name", None)
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in _TAKEN:
            raise _Refused("Its name is not allowed.")
        if getattr(kind, "version", None) is None:
            raise _Refused("It has no version.")
        if any(each.name == name and each.extension for each in self.all):
            raise _Refused("Another extension has the same name.")

    def prepare_routes(self, taken: set[str]) -> None:
        """Ask for the routes. `taken` are the first parts of paths that CoreVision uses itself."""
        for each in self._usable():
            assert each.extension is not None  # noqa: S101 - _usable checked it
            try:
                routers = _limited(partial(_routers, each.extension), LOAD_SECONDS)
                parts = {_first_part(route) for router in routers for route in router.routes}
                if used := parts & taken:
                    raise _Refused(f"It wants addresses that are in use: {', '.join(used)}.")
            except _Refused as error:
                each.fail(str(error))
            except _TooSlow:
                each.fail(f"Its routes did not come within {LOAD_SECONDS:.0f} seconds.")
            except Exception:
                each.fail(f"Its routes could not be read. {_SEE_LOG}", trace=True)
            else:
                taken |= parts
                each.routers = routers

    def _usable(self) -> list[Loaded]:
        return [each for each in self.all if each.extension and each.state is not State.FAILED]

    # ---- Tables

    def migrate(self, engine: Engine) -> None:
        too_slow = False
        for each in self._usable():
            if each.migrations is None:
                continue
            if too_slow:
                # Alembic can only do one at a time in a process, and that one goes on.
                each.fail("Its tables were not looked at, because those of another took too long.")
                continue
            try:
                _limited(partial(_upgrade, engine, each.name, each.migrations), MIGRATE_SECONDS)
            except _TooSlow:
                # The process ends soon, and its transaction with it.
                too_slow = True
                each.fail(f"Its tables took longer than {MIGRATE_SECONDS:.0f} seconds.")
            except Exception:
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
            try:
                if each.migrations is not None:
                    with context.engine.connect() as connection:
                        if not is_current(connection, each.name, each.migrations):
                            raise _Refused(f"Its tables are not up to date. {_SEE_MIGRATE}")
                each.has_tables = True
                extension.start(context)
            except OperationalError as error:
                with context.engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                raise _DatabaseAnswers from error

        tries = 0
        while True:
            try:
                await _in_thread(start, START_SECONDS, too_late=extension.stop)
            except (OperationalError, _DatabaseAnswers) as error:
                # After a restart of the computer the database can be later than the backend.
                tries += isinstance(error, _DatabaseAnswers)
                if tries >= MOST_TRIES:
                    return each.fail(f"It could not start. {_SEE_LOG}", trace=True)
                each.problem = "It waits for a database."
                logger.warning(
                    "Extension '%s' waits for a database: %s",
                    each.name,
                    type(error.__cause__ or error).__name__,
                    extra=each.log,
                )
                await asyncio.sleep(retry_seconds)
            except _Refused as error:
                return each.fail(str(error))
            except _TooSlow:
                return each.fail(f"It did not start within {START_SECONDS:.0f} seconds.")
            except Exception:
                return each.fail(f"It could not start. {_SEE_LOG}", trace=True)
            else:
                each.state, each.problem = State.ACTIVE, None
                logger.info("Extension '%s' is active", each.name, extra=each.log)
                break
        try:  # something can have changed since it read it
            await _in_thread(extension.after_change, START_SECONDS)
        except Exception:
            each.count_error("after_change")

    async def stop(self) -> None:
        await asyncio.gather(*(self._stop(each) for each in self._active()))

    async def _stop(self, each: Loaded) -> None:
        assert each.extension is not None  # noqa: S101 - _active checked it
        try:
            await _in_thread(each.extension.stop, STOP_SECONDS)
        except Exception:
            each.count_error("stop")

    def _active(self) -> Iterator[Loaded]:
        return (each for each in self.all if each.extension and each.state is State.ACTIVE)

    # ---- What happens in CoreVision

    def on_event(self, run_id: int, event: DetectionEvent) -> None:
        for each in self._active():
            try:
                each.extension.on_event(run_id, event)  # type: ignore[union-attr]
            except (Exception, SystemExit):
                each.count_error("on_event")

    def before_delete(self, db: Session, kind: Kind, item_id: int, name: str) -> None:
        self._refuse_while_starting()
        for each in self._active():
            with _named(each, "before_delete"):
                each.extension.before_delete(db, kind, item_id, name)  # type: ignore[union-attr]
        for each in self.all:
            if each.state is not State.FAILED or not each.has_tables:
                continue
            # Its data is still there, and a wrong setting must not cost it. But as it is broken,
            # only a refusal counts: other errors must not stop the base.
            try:
                with db.begin_nested():
                    each.extension.before_delete(db, kind, item_id, name)  # type: ignore[union-attr]
            except (Conflict, OperationalError):  # the second: a fault of the database, not its own
                raise
            except (Exception, SystemExit):
                each.count_error("before_delete")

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
            except (Exception, SystemExit):  # the change is made already
                each.count_error("after_change")

    def metrics(self, engine: Engine) -> bytes:
        """In the format of Prometheus. Each in a thread and with a connection of its own, and never
        two for one extension, so that one that hangs takes no more than that."""
        found = b""
        for each in self._active():
            try:
                if not each.measuring.acquire(timeout=METRICS_SECONDS):
                    raise _TooSlow("the call before has not returned")
                found += _limited(
                    partial(_measure, each, engine), METRICS_SECONDS, at_end=each.measuring.release
                )
            except Exception:
                each.count_error("metrics")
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
        if kind and not issubclass(kind, CoreVisionError):
            self._loaded.count_error(self._part)
            if not issubclass(kind, Exception):  # such as sys.exit()
                raise RuntimeError(f"ended with {kind.__name__}")


def _first_part(route: object) -> str:
    # Others, like mounted apps, would not get the checks that CoreVision adds to its routes.
    if not isinstance(route, APIRoute):
        raise _Refused("It has a route that is not a normal API route.")
    if not route.path.startswith(PREFIX):
        raise _Refused(f"It wants an address outside {PREFIX}.")
    part = route.path.removeprefix(PREFIX).split("/")[0]
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", part):
        raise _Refused("It wants an address that begins with a variable part.")
    return part


def _name_of(package: Distribution) -> str:
    try:
        return str(package.metadata["Name"])
    except Exception:
        return "unnamed"


def _routers(extension: Extension) -> tuple[APIRouter, ...]:
    """Copies with the routes of now: what is added later would not be checked."""
    copies = []
    for router in extension.routers():
        if not isinstance(router, APIRouter):
            raise _Refused("It has routes that are not in an APIRouter.")
        for route in router.routes:
            _first_part(route)
        plain = type(APIRouter().lifespan_context)
        if router.on_startup or router.on_shutdown or type(router.lifespan_context) is not plain:
            raise _Refused(
                "Its routes want to run something at the start. That belongs in start()."
            )
        copy = APIRouter()
        copy.routes.extend(router.routes)
        copies.append(copy)
    # One route that cannot be described would take the description of all others with it.
    probe = FastAPI()
    for copy in copies:
        probe.include_router(copy)
    probe.openapi()
    return tuple(copies)


def _upgrade(engine: Engine, name: str, folder: Path) -> None:
    with engine.begin() as connection:
        upgrade(connection, name, folder)


class _Measured(Collector):
    def __init__(self, metrics: list[Metric]) -> None:
        self._metrics = metrics

    def collect(self) -> Iterable[Metric]:
        return self._metrics


def _measure(each: Loaded, engine: Engine) -> bytes:
    with Session(engine) as db:
        metrics = [*each.extension.metrics(db)]  # type: ignore[union-attr]
    names = {m.name for m in metrics} | {s.name for m in metrics for s in m.samples}
    if not all(name.startswith(f"corevision_{each.name}_") for name in names):
        raise ValueError("a metric has a name that does not belong to the extension")
    registry = CollectorRegistry()
    registry.register(_Measured(metrics))
    return generate_latest(registry)


def _limited[T](
    work: Callable[[], T], seconds: float, at_end: Callable[[], None] = lambda: None
) -> T:
    """In a thread, so that one that hangs, or that wants to end the process, does neither here.
    `at_end` is called when `work` has really ended, or could not begin."""
    results: list[T] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            results.append(work())
        except BaseException as error:
            errors.append(error)
        finally:
            at_end()

    thread = threading.Thread(target=run, daemon=True)
    try:
        thread.start()
    except RuntimeError:  # the system has no more threads
        at_end()
        raise
    thread.join(seconds)
    if errors:
        raise _as_exception(errors[0])
    if not results:
        raise _TooSlow
    return results[0]


def _as_exception(error: BaseException) -> Exception:
    return error if isinstance(error, Exception) else RuntimeError(f"ended with {error!r}")


async def _in_thread(
    work: Callable[[], None], seconds: float, too_late: Callable[[], None] | None = None
) -> None:
    """Unlike asyncio.to_thread, one that hangs does not hold up the end of the process. `too_late`
    is called when `work` ends well but nobody waits for it any more."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[None] = loop.create_future()
    lock = threading.Lock()
    given_up = ended_well = False

    def finish(error: BaseException | None) -> None:
        if done.done():
            return
        if error is None:
            done.set_result(None)
        else:
            done.set_exception(_as_exception(error))

    def clean_up() -> None:
        if too_late is not None:
            try:
                too_late()
            except BaseException:
                logger.exception("An extension that started too late could not be stopped")

    def run() -> None:
        nonlocal ended_well
        failed: BaseException | None = None
        try:
            work()
        except BaseException as error:
            failed = error
        with lock:
            ended_well = failed is None
            late = given_up
        if late and ended_well:
            clean_up()
        with contextlib.suppress(RuntimeError):  # the loop has ended meanwhile
            loop.call_soon_threadsafe(finish, failed)

    threading.Thread(target=run, daemon=True).start()
    try:
        await asyncio.wait({done}, timeout=seconds)
        in_time = done.done()
    except asyncio.CancelledError:
        in_time = False
        raise
    finally:
        if not in_time:
            done.cancel()
            with lock:
                given_up = True
                just_now = ended_well
            if just_now:
                threading.Thread(target=clean_up, daemon=True).start()
    if not in_time:
        raise _TooSlow
    done.result()
