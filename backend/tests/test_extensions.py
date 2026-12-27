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
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.errors import Conflict, Unavailable
from app.extensions import INTERFACE, Context, Extension, manager
from app.extensions.manager import Extensions, State
from app.extensions.migrations import is_current, upgrade
from app.main import create_app
from tests.example_extension import Notes
from tests.fakes import FakeChecker, FakeRuntime, FakeTriton
from tests.helpers import API, BASE_URL, error_code, report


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
    app = create_app(
        settings,
        checker=FakeChecker(),
        triton=FakeTriton(),
        runtime=FakeRuntime(),
        installed=extensions,
        poll_seconds=3600,
    )
    with TestClient(app, base_url=BASE_URL) as client:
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


# ---- Broken ones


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
        (like(start=broken), "could not start"),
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
        "/api/v1/config",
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


def run(extensions: Extensions, retry_seconds: float = 0.01) -> None:
    context = Context(engine=create_engine("sqlite://", poolclass=StaticPool), own_hosts=())
    asyncio.run(extensions.run(context, retry_seconds))


def test_it_waits_for_a_database_that_is_late() -> None:
    tries: list[int] = []

    def start(*_: object) -> None:
        tries.append(1)
        if len(tries) < 4:
            raise OperationalError("SELECT 1", {}, Exception("starting up"))

    extensions = Extensions([like(start=start)])
    run(extensions)
    assert len(tries) == 4
    assert extensions.all[0].state is State.ACTIVE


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
    extensions = Extensions([like(after_change=broken), Notes])
    extensions.all[1].extension.migrations = None  # type: ignore[union-attr,misc]
    run(extensions)
    extensions.after_change()
    assert extensions.all[0].errors == {"after_change": 1}
    assert extensions.all[1].extension.reloads == 1  # type: ignore[union-attr]


def test_only_its_own_metrics() -> None:
    def foreign(*_: object) -> list[GaugeMetricFamily]:
        return [GaugeMetricFamily("nightglass_pipeline_state", "Not mine", value=1)]

    extensions = Extensions([like(metrics=foreign), like(name="other", metrics=broken), Notes])
    extensions.all[2].extension.migrations = None  # type: ignore[union-attr,misc]
    run(extensions)
    with Session() as db:
        assert [m.name for m in extensions.metrics(db)] == ["nightglass_notes_events"]
    assert extensions.all[0].errors == extensions.all[1].errors == {"metrics": 1}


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
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE cameras (id INTEGER PRIMARY KEY)"))
    extensions = Extensions([like(migrations=tmp_path), Notes])
    extensions.migrate(engine)
    assert [each.state for each in extensions.all] == [State.FAILED, State.STARTING]
    assert "notes_notes" in inspect(engine).get_table_names()


@pytest.fixture(autouse=True)
def _logging() -> Iterator[None]:
    """create_app sends the log to the output of the test that made it."""
    root = logging.getLogger()
    before = root.handlers[:], root.level
    yield
    root.handlers[:], level = before
    root.setLevel(level)
