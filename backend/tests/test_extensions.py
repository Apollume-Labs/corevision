"""Extensions without a database. What needs one is in test_extensions_database.py."""

import asyncio
import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from prometheus_client.core import GaugeMetricFamily
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.event import listen
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.errors import Conflict, Unavailable
from app.extensions import INTERFACE, Context, Extension, manager
from app.extensions.manager import Extensions, State
from app.extensions.migrations import is_current, upgrade, without_extensions
from tests.example_extension import Notes
from tests.fakes import FakeChecker, FakeRuntime, FakeTriton
from tests.helpers import API, AUTH, BASE_URL, error_code, make_app, report


class Plain(Extension):
    name = "plain"
    version = "2"
    interface = INTERFACE


class NotesWithoutTables(Notes):
    migrations = None


def like(**parts: Any) -> type[Extension]:
    return type("Other", (Plain,), parts)


def broken(*_: object, **__: object) -> Any:
    raise RuntimeError("S3cretX")


def interrupted(*_: object, **__: object) -> Any:
    raise KeyboardInterrupt


class Opaque:
    pass


class Indescribable(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    thing: Opaque


def indescribable(_: object) -> list[APIRouter]:
    made = APIRouter()

    @made.post("/api/v1/things")
    def add(body: Indescribable) -> None: ...

    return [made]


def wait_for(condition: Callable[[], object]) -> None:
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.01)


@contextmanager
def running(*kinds: type[Extension] | EntryPoint) -> Iterator[tuple[TestClient, Extensions]]:
    """The whole backend, with a database that does not answer."""
    settings = Settings(database_url="postgresql://nobody@127.0.0.1:1/nothing")
    extensions = Extensions(kinds)
    app = make_app(
        settings,
        checker=FakeChecker(),
        triton=FakeTriton(),
        runtime=FakeRuntime(),
        installed=extensions,
        poll_seconds=3600,
    )
    with TestClient(app, base_url=BASE_URL, headers=AUTH) as client:
        wait_for(lambda: all(each.state is not State.STARTING for each in extensions.all))
        yield client, extensions


def listed(client: TestClient) -> list[dict[str, Any]]:
    response = client.get(f"{API}/extensions")
    assert response.status_code == 200
    return response.json()


def event(pipeline_id: int = 1, run_id: int = 3) -> dict[str, Any]:
    return {
        "type": "detections",
        "run_id": run_id,
        "event": {
            "pipeline_id": pipeline_id,
            "camera_id": 1,
            "ts": 1.0,
            "frame_id": 1,
            "frame_width": 1920,
            "frame_height": 1080,
            "detections": [],
        },
    }


def live_of(client: TestClient) -> Any:
    app = client.app
    assert isinstance(app, FastAPI)
    return app.state.services.live


# ---- Without and with


def test_nothing_is_installed_by_default() -> None:
    assert Extensions().all == []
    with running() as (client, _):
        assert listed(client) == []


def test_an_extension_has_routes_files_and_events() -> None:
    with running(NotesWithoutTables) as (client, extensions):
        assert listed(client) == [
            {
                "name": "notes",
                "version": "1.0",
                "state": "active",
                "problem": None,
                "script": "extensions/notes/extension.js",
            }
        ]
        assert f"{API}/notes" in client.get("/openapi.json").json()["paths"]
        script = client.get("/extensions/notes/extension.js")
        assert script.status_code == 200
        assert "javascript" in script.headers["content-type"]
        page = client.get("/")
        for header in ("content-security-policy", "x-content-type-options", "cache-control"):
            assert script.headers[header] == page.headers[header]
        assert client.get("/extensions/notes/../__init__.py").status_code == 404
        assert client.get("/extensions/notes/%2e%2e/__init__.py").status_code == 404

        live_of(client).set_current(1, 3)
        report(client, event(), event(run_id=2), event(pipeline_id=9))
        notes = extensions.all[0].extension
        assert isinstance(notes, Notes)
        assert [(run, e.pipeline_id) for run, e in notes.events] == [(3, 1)]
        assert notes.context is not None
        assert "nothing" not in notes.context.own_hosts
        assert not notes.stopped.is_set()
    assert notes.stopped.is_set()


def test_routes_of_an_extension_get_the_same_checks_of_origin() -> None:
    with running(NotesWithoutTables) as (client, _):
        answer = client.get(f"{API}/notes", headers={"Origin": "http://evil.example"})
        assert error_code(answer, 403) == "origin_not_allowed"


def test_installed_packages_are_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    info = tmp_path / "found_by_entry_point-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: found-by-entry-point\nVersion: 1\n"
    )
    (info / "entry_points.txt").write_text(
        "[nightglass.extensions]\nplain = tests.test_extensions:Plain\n"
        "gone = no_such_module_here:Thing\n"
    )
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    found = {each.name: each for each in Extensions().all}
    assert found["plain"].state is State.STARTING
    assert found["gone"].state is State.FAILED


def test_a_package_with_a_damaged_list_does_not_hide_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lists = {
        "good": b"[nightglass.extensions]\nplain = tests.test_extensions:Plain\n",
        "bad": b"[nightglass.extensions]\nno equals sign\n",
        "worse": b"[nightglass.extensions]\n\xff\xfe = x:y\n",
    }
    for name, content in lists.items():
        info = tmp_path / f"{name}-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1\n")
        (info / "entry_points.txt").write_bytes(content)
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    found = {each.name: each.state for each in Extensions().all}
    assert found == {"bad": State.FAILED, "worse": State.FAILED, "plain": State.STARTING}


# ---- Broken ones


@pytest.mark.parametrize("part", ["__init__", "routers"])
def test_loading_that_hangs_ends(part: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager, "LOAD_SECONDS", 0.2)
    with running(like(**{part: lambda *_: time.sleep(3)}), like(name="good")) as (client, _):
        assert [each["state"] for each in listed(client)] == ["failed", "active"]


def test_routes_that_are_added_later_are_not_served() -> None:
    made = APIRouter()
    made.add_api_route("/api/v1/things", lambda: "mine")

    def start(*_: object) -> None:
        made.add_api_route("/api/v2/late", lambda: "late")

    with running(like(routers=lambda _: [made], start=start)) as (client, _):
        assert client.get(f"{API}/things").json() == "mine"
        assert client.get("/api/v2/late").status_code == 404


@pytest.mark.parametrize(
    ("kind", "problem"),
    [
        (
            like(interface=INTERFACE + 1),
            "extension interface 2, but this version of Nightglass has",
        ),
        (like(interface=None), "extension interface None"),
        (like(name="Bad-Name"), "name is not allowed"),
        (like(name="pipeline"), "name is not allowed"),
        (like(name=7), "name is not allowed"),
        (like(version=None), "no version"),
        (like(__init__=broken), "could not be loaded"),
        (like(routers=broken), "routes could not be read"),
        (like(__init__=interrupted), "could not be loaded"),
        (like(dashboard=property(broken)), "could not be loaded"),
        (like(dashboard=Path("no-such-folder")), "has no extension.js"),
        (like(routers=lambda _: [FastAPI(openapi_url=None)]), "not in an APIRouter"),
        (like(routers=lambda _: [APIRouter(lifespan=broken)]), "belongs in start()"),
        (like(routers=lambda _: [APIRouter(on_startup=[broken])]), "belongs in start()"),
        (like(routers=indescribable), "routes could not be read"),
        (like(start=broken), "could not start"),
        (like(start=interrupted), "could not start"),
        (like(start=lambda *_: sys.exit(3)), "could not start"),
        (EntryPoint("lost", "no_such_module_here:Thing", manager.GROUP), "could not be loaded"),
        (EntryPoint("odd", "json:dumps", manager.GROUP), "does not name an Extension"),
    ],
)
def test_the_backend_runs_without_a_broken_extension(
    kind: Any,
    problem: str,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    with running(kind, like(name="good")) as (client, _):
        bad, good = listed(client)
        assert bad["state"] == "failed"
        assert problem in bad["problem"]
        assert "S3cretX" not in bad["problem"]
        assert bad["script"] is None
        assert good["state"] == "active"
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/openapi.json").status_code == 200
    # In JSON on the output as soon as the app is made, and in caplog before that.
    assert problem in caplog.text + capsys.readouterr().out


def router(path: str) -> Callable[[object], list[APIRouter]]:
    def routers(_: object) -> list[APIRouter]:
        made = APIRouter()
        made.add_api_route(path, lambda: "mine")
        return [made]

    return routers


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/cameras/mine",
        "/api/v1/extensions",
        "/api/v1/session",
        "/api/v1/tokens",
        "/api/v1/{anything}",
        "/api/v2/mine",
        "/health/mine",
        "/internal/mine",
        "/mine",
    ],
)
def test_an_extension_cannot_take_addresses(path: str) -> None:
    with running(like(routers=router(path))) as (client, _):
        assert listed(client)[0]["state"] == "failed"
        assert client.get(path).text != '"mine"'


def test_two_extensions_cannot_have_the_same_name_or_address() -> None:
    one = like(name="one", routers=router("/api/v1/things"))
    two = like(name="two", routers=router("/api/v1/things/more"))
    with running(one, two, like(name="one")) as (client, _):
        assert [each["state"] for each in listed(client)] == ["active", "failed", "failed"]
        assert client.get(f"{API}/things").json() == "mine"


def test_mounted_apps_are_refused() -> None:
    made = APIRouter()
    made.mount("/api/v1/mine", FastAPI())
    assert _state_with_routes(made) is State.FAILED


def _state_with_routes(made: APIRouter) -> State:
    extensions = Extensions([like(routers=lambda _: [made])])
    extensions.prepare_routes(set())
    return extensions.all[0].state


def test_routes_and_pages_of_one_that_failed_later_are_off() -> None:
    kind = like(start=broken, routers=router("/api/v1/things"))
    with running(kind) as (client, _):
        assert error_code(client.get(f"{API}/things"), 503) == "extension_unavailable"


def test_an_error_in_an_event_is_counted_and_logged_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    good = like(name="good", on_event=lambda self, *_: setattr(self, "seen", True))
    with running(like(on_event=broken), good) as (client, extensions):
        live_of(client).set_current(1, 3)
        report(client, *[event()] * 5)
        assert extensions.all[0].errors == {"on_event": 5}
        assert extensions.all[1].extension.seen  # type: ignore[union-attr]
    assert capsys.readouterr().out.count("failed in on_event") == 1


def test_a_start_that_hangs_holds_up_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager, "START_SECONDS", 0.2)
    release = threading.Event()
    started = time.monotonic()
    with running(like(start=lambda *_: release.wait(30))) as (client, _):
        assert "did not start within" in listed(client)[0]["problem"]
    assert time.monotonic() - started < 10
    release.set()


# ---- Parts of the manager


def memory() -> Engine:
    return create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )


def run(extensions: Extensions, engine: Engine | None = None) -> None:
    asyncio.run(extensions.run(Context(engine=engine or memory(), own_hosts=()), 0.01))


def test_it_waits_for_a_database_that_is_late() -> None:
    tries: list[int] = []

    def start(*_: object) -> None:
        tries.append(1)
        if len(tries) < 4:
            raise OperationalError("SELECT 1", {}, Exception("starting up"))

    def answers(*_: object) -> None:
        if len(tries) < 4:
            raise OperationalError("SELECT 1", {}, Exception("starting up"))

    engine = memory()
    listen(engine, "before_cursor_execute", answers)
    extensions = Extensions([like(start=start)])
    run(extensions, engine)
    assert len(tries) == 4
    assert (extensions.all[0].state, extensions.all[0].problem) == (State.ACTIVE, None)


def test_a_database_of_its_own_that_never_answers_blocks_nothing() -> None:
    def start(*_: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("password S3cretX"))

    extensions = Extensions([like(start=start)])
    run(extensions)
    assert extensions.all[0].state is State.FAILED
    assert "S3cretX" not in str(extensions.all[0].problem)
    with Session() as db:
        extensions.before_delete(db, "camera", 1, "Gate")


def test_what_starts_too_late_is_stopped_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager, "START_SECONDS", 0.1)
    stopped = threading.Event()
    kind = like(start=lambda *_: time.sleep(0.4), stop=lambda _: stopped.set())
    extensions = Extensions([kind])
    run(extensions)
    assert extensions.all[0].state is State.FAILED
    assert stopped.wait(5)


def test_a_timeout_inside_start_is_not_called_a_slow_start() -> None:
    def start(*_: object) -> None:
        raise TimeoutError("S3cretX")

    extensions = Extensions([like(start=start)])
    run(extensions)
    assert "could not start" in str(extensions.all[0].problem)


def test_changes_wait_until_an_extension_has_started() -> None:
    extensions = Extensions([Plain])
    with Session() as db:
        with pytest.raises(Unavailable):
            extensions.before_delete(db, "camera", 1, "Gate")
        with pytest.raises(Unavailable):
            extensions.pipeline_changed(db, 1, frozenset({"name"}))
        extensions.pipeline_changed(db, 1, frozenset())
        extensions.all[0].fail("on purpose")
        extensions.before_delete(db, "camera", 1, "Gate")


def test_one_that_could_not_start_still_keeps_its_data() -> None:
    def refuse(*_: object) -> None:
        raise Conflict("busy", "No")

    keeps = like(name="keeps", start=broken, before_delete=refuse)
    fails = like(name="fails", start=broken, before_delete=broken)
    extensions = Extensions([fails, keeps])
    run(extensions)
    with Session(memory()) as db:
        with pytest.raises(Conflict):
            extensions.before_delete(db, "camera", 1, "Gate")
        assert extensions.all[0].errors == {"before_delete": 1}  # which stopped nothing
        assert not extensions.all[1].errors
        extensions.all[1].has_tables = False
        extensions.before_delete(db, "camera", 1, "Gate")


def test_a_fault_of_the_database_is_not_taken_for_a_broken_extension() -> None:
    def deadlock(*_: object) -> None:
        raise OperationalError("SELECT", {}, Exception("deadlock detected"))

    extensions = Extensions([like(start=broken, before_delete=deadlock)])
    run(extensions)
    with Session(memory()) as db, pytest.raises(OperationalError):
        extensions.before_delete(db, "camera", 1, "Gate")
    assert not extensions.all[0].errors


def test_a_refusal_is_passed_on_and_an_error_too() -> None:
    def refuse(*_: object) -> None:
        raise Conflict("busy", "No")

    extensions = Extensions([like(before_delete=refuse, pipeline_changed=broken)])
    run(extensions)
    with Session() as db:
        with pytest.raises(Conflict):
            extensions.before_delete(db, "camera", 1, "Gate")
        assert not extensions.all[0].errors
        with pytest.raises(RuntimeError):
            extensions.pipeline_changed(db, 1, frozenset({"name"}))
        assert extensions.all[0].errors == {"pipeline_changed": 1}


def test_an_error_after_a_change_does_not_undo_it() -> None:
    ends = like(name="ends", after_change=lambda _: sys.exit(1))
    extensions = Extensions([like(after_change=broken), ends, NotesWithoutTables])
    run(extensions)  # also once after the start, as something can have changed meanwhile
    extensions.after_change()
    assert extensions.all[0].errors == extensions.all[1].errors == {"after_change": 2}
    assert extensions.all[2].extension.reloads == 2  # type: ignore[union-attr]


def test_only_its_own_metrics() -> None:
    def foreign(*_: object) -> list[GaugeMetricFamily]:
        return [GaugeMetricFamily("nightglass_pipeline_state", "Not mine", value=1)]

    def hidden(*_: object) -> list[GaugeMetricFamily]:
        family = GaugeMetricFamily("nightglass_hidden_things", "Mine")
        family.add_sample("nightglass_pipeline_state", {}, 1)
        return [family]

    def empty(*_: object) -> list[GaugeMetricFamily]:
        family = GaugeMetricFamily("nightglass_empty_sum", "Of no rows")
        family.add_sample("nightglass_empty_sum", {}, None)  # type: ignore[arg-type]
        return [family]

    kinds = [
        like(metrics=foreign),
        like(name="other", metrics=broken),
        like(name="hidden", metrics=hidden),
        like(name="empty", metrics=empty),
        like(name="ends", metrics=lambda *_: sys.exit(1)),
    ]
    extensions = Extensions([*kinds, NotesWithoutTables])
    run(extensions)
    text_of = extensions.metrics(memory()).decode()
    lines = [line for line in text_of.splitlines() if not line.startswith("#")]
    assert lines == ["nightglass_notes_events 0.0"]
    assert [each.errors for each in extensions.all] == [{"metrics": 1}] * 5 + [{}]


def test_metrics_that_hang_take_one_thread_and_no_more(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager, "METRICS_SECONDS", 0.05)
    release = threading.Event()
    calls: list[int] = []

    def hang(*_: object) -> list[GaugeMetricFamily]:
        calls.append(1)
        release.wait(30)
        return []

    extensions = Extensions([like(metrics=hang)])
    run(extensions)
    for _ in range(5):
        assert extensions.metrics(memory()) == b""
    assert (len(calls), extensions.all[0].errors) == (1, {"metrics": 5})
    release.set()
    wait_for(lambda: not extensions.all[0].measuring.locked())
    extensions.metrics(memory())
    assert len(calls) == 2


# ---- Tables


def test_tables_have_their_own_version_table() -> None:
    engine = create_engine("sqlite://", poolclass=StaticPool)
    folder = Notes.migrations
    assert folder is not None
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE cameras (id INTEGER PRIMARY KEY)"))
        assert not is_current(connection, "notes", folder)
        upgrade(connection, "notes", folder)
        assert is_current(connection, "notes", folder)
        upgrade(connection, "notes", folder)
    assert set(inspect(engine).get_table_names()) == {
        "cameras",
        "notes_notes",
        "alembic_version_notes",
    }


def test_it_does_not_start_with_old_tables() -> None:
    extensions = Extensions([Notes])
    run(extensions)
    assert extensions.all[0].state is State.FAILED
    assert "tables are not up to date" in str(extensions.all[0].problem)


def test_a_failed_migration_leaves_the_others_alone(tmp_path: Path) -> None:
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "one.py").write_text(
        "revision = 'a1'\ndown_revision = None\ndef upgrade():\n    raise RuntimeError('S3cretX')\n"
    )
    engine = memory()
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE cameras (id INTEGER PRIMARY KEY)"))
    extensions = Extensions([like(migrations=tmp_path), Notes])
    extensions.migrate(engine)
    assert [each.state for each in extensions.all] == [State.FAILED, State.STARTING]
    assert "notes_notes" in inspect(engine).get_table_names()


@pytest.fixture
def ends_its_threads() -> Iterator[None]:
    """A migration that still runs would disturb the next test: Alembic has one state for all."""
    before = set(threading.enumerate())
    yield
    for thread in set(threading.enumerate()) - before:
        thread.join(10)
        assert not thread.is_alive()


def test_a_migration_that_hangs_does_not_hold_up_the_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends_its_threads: None
) -> None:
    monkeypatch.setattr(manager, "MIGRATE_SECONDS", 0.2)
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "one.py").write_text(
        "import time\nrevision = 'a1'\ndown_revision = None\ndef upgrade():\n    time.sleep(2)\n"
    )
    extensions = Extensions([like(migrations=tmp_path)])
    started = time.monotonic()
    extensions.migrate(memory())
    assert time.monotonic() - started < 1.5
    assert extensions.all[0].state is State.FAILED


def test_nothing_is_migrated_after_one_that_hangs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends_its_threads: None
) -> None:
    """Alembic has one state for the whole process, so its later steps would go to the next one."""
    monkeypatch.setattr(manager, "MIGRATE_SECONDS", 0.2)
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "one.py").write_text(
        "import time\nrevision = 'a1'\ndown_revision = None\ndef upgrade():\n    time.sleep(1)\n"
    )
    engine = memory()
    extensions = Extensions([like(migrations=tmp_path), Notes])
    extensions.migrate(engine)
    assert [each.state for each in extensions.all] == [State.FAILED, State.FAILED]
    assert "another took too long" in str(extensions.all[1].problem)


def test_metrics_come_back_after_a_thread_could_not_start(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_: object) -> None:
        raise RuntimeError("can't start new thread")

    extensions = Extensions([Plain])
    extensions.all[0].state = State.ACTIVE
    with monkeypatch.context() as patched:
        patched.setattr("threading.Thread.start", refuse)
        extensions.metrics(memory())
    assert extensions.all[0].errors["metrics"] == 1
    extensions.metrics(memory())
    assert extensions.all[0].errors["metrics"] == 1


def test_a_nested_router_is_refused_for_the_right_reason() -> None:
    outer = APIRouter()
    outer.include_router(router("/api/v1/mine")(None)[0])
    with running(like(routers=lambda _: [outer])) as (client, _):
        assert "normal API route" in str(listed(client)[0]["problem"])


def test_a_leftover_of_an_older_version_does_not_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for place, target in (("new", "tests.test_extensions:Plain"), ("old", "gone.away:Plain")):
        info = tmp_path / place / "Pk_x-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: Pk_x\nVersion: 1\n")
        (info / "entry_points.txt").write_text(f"[nightglass.extensions]\nplain = {target}\n")
    monkeypatch.setattr(sys, "path", [str(tmp_path / "new"), str(tmp_path / "old"), *sys.path])
    assert [(e.name, e.state) for e in Extensions().all] == [("plain", State.STARTING)]


def test_alembic_does_not_want_to_drop_tables_of_extensions() -> None:
    engine = memory()
    names = ("cameras", "old_things", "notes_notes", "notesbook", "alembic_version_notes")
    with engine.begin() as connection:
        for name in names:
            connection.execute(text(f"CREATE TABLE {name} (id INTEGER)"))
    with engine.connect() as connection:
        include = without_extensions(connection, {"cameras"})
        assert not connection.in_transaction()
    assert [name for name in names if include(name, "table", {})] == [
        "cameras",
        "old_things",  # no extension has it, so it is a mistake that Alembic must show
        "notesbook",
    ]
    assert include("notes_id", "column", {})


@pytest.fixture(autouse=True)
def _logging() -> Iterator[None]:
    """create_app sends the log to the output of the test that made it."""
    root = logging.getLogger()
    before = root.handlers[:], root.level
    yield
    root.handlers[:], level = before
    root.setLevel(level)
