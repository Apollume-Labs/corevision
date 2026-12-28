"""The example extension with a real database: its tables, and what it is asked before changes."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from alembic import command
from app.core.config import Settings
from app.extensions.manager import Extensions, State
from app.migrate import ALEMBIC_INI, migrate
from tests.example_extension import Notes
from tests.fakes import FakeChecker, FakeRuntime, FakeTriton
from tests.helpers import API, AUTH, BASE_URL, add_camera, add_pipeline, error_code, make_app


@pytest.fixture
def tables(client: TestClient, engine: Engine) -> Iterator[None]:
    migrate(extensions=Extensions([Notes]))
    yield
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE notes_notes, alembic_version_notes"))


@pytest.fixture
def notes(tables: None, settings: Settings) -> Iterator[tuple[TestClient, Notes]]:
    extensions = Extensions([Notes])
    app = make_app(
        settings,
        checker=FakeChecker(),
        triton=FakeTriton(),
        runtime=FakeRuntime(),
        installed=extensions,
        poll_seconds=3600,
    )
    with TestClient(app, base_url=BASE_URL, headers=AUTH) as with_notes:
        end = time.monotonic() + 10
        while extensions.all[0].state is State.STARTING and time.monotonic() < end:
            time.sleep(0.01)
        extension = extensions.all[0].extension
        assert extensions.all[0].state is State.ACTIVE
        assert isinstance(extension, Notes)
        yield with_notes, extension


def add_note(client: TestClient, camera_id: int, keep: bool) -> None:
    body = {"camera_id": camera_id, "note": "Clean it", "keep": keep}
    assert client.post(f"{API}/notes", json=body).status_code == 201


def test_migrating_again_changes_nothing(tables: None, engine: Engine) -> None:
    migrate(extensions=Extensions([Notes]))
    assert "notes_notes" in inspect(engine).get_table_names()


def test_alembic_still_finds_nothing_to_change(tables: None) -> None:
    command.check(Config(ALEMBIC_INI))


def test_a_failed_migration_leaves_no_half_tables(
    client: TestClient, engine: Engine, tmp_path: Path
) -> None:
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "one.py").write_text(
        "from alembic import op\nrevision = 'a1'\ndown_revision = None\n"
        "def upgrade():\n    op.execute('CREATE TABLE half_done (id integer)')\n"
        "    raise ValueError\n"
    )
    kind = type("Half", (Notes,), {"name": "half", "migrations": tmp_path})
    migrate(extensions=Extensions([kind]))
    left = inspect(engine).get_table_names()
    assert not {"half_done", "alembic_version_half"} & set(left)


def test_it_can_refuse_a_deletion(notes: tuple[TestClient, Notes]) -> None:
    client, extension = notes
    camera = add_camera(client)["id"]
    add_note(client, camera, keep=True)
    before = extension.reloads
    answer = client.delete(f"{API}/cameras/{camera}")
    assert error_code(answer, 409) == "camera_has_notes"
    assert client.get(f"{API}/cameras/{camera}").status_code == 200
    assert extension.reloads == before


def test_its_rows_go_with_the_camera(notes: tuple[TestClient, Notes]) -> None:
    client, extension = notes
    camera = add_camera(client)["id"]
    add_note(client, camera, keep=False)
    before = extension.reloads
    assert client.delete(f"{API}/cameras/{camera}").status_code == 204
    assert client.get(f"{API}/notes").json() == []
    assert extension.reloads == before + 1


def test_it_hears_which_fields_of_a_pipeline_changed(notes: tuple[TestClient, Notes]) -> None:
    client, extension = notes
    pipeline = add_pipeline(client, threshold=0.5)
    address = f"{API}/pipelines/{pipeline['id']}"
    same = {"threshold": 0.5, "camera_ids": pipeline["camera_ids"]}
    assert client.patch(address, json=same).status_code == 200
    assert extension.changes == []
    assert client.patch(address, json={"threshold": 0.7, "name": "Entrance"}).status_code == 200
    assert extension.changes == [(pipeline["id"], frozenset({"threshold"}))]
    add_pipeline(client, name="Second")
    assert error_code(client.patch(address, json={"name": "Second"}), 409) == "name_taken"
    assert len(extension.changes) == 1


def test_a_failed_notice_undoes_the_change(
    notes: tuple[TestClient, Notes], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, extension = notes
    pipeline = add_pipeline(client, threshold=0.5)
    address = f"{API}/pipelines/{pipeline['id']}"

    def fail(*_: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(extension, "pipeline_changed", fail)
    assert client.patch(address, json={"threshold": 0.7}).status_code == 500
    assert client.get(address).json()["threshold"] == 0.5


def test_its_metrics_are_beside_those_of_corevision(notes: tuple[TestClient, Notes]) -> None:
    client, _ = notes
    text_of = client.get("/metrics").text
    assert "corevision_notes_events 0.0" in text_of
    assert 'corevision_extension_active{extension="notes"} 1.0' in text_of


def test_corevision_works_after_the_extension_was_removed(
    notes: tuple[TestClient, Notes], client: TestClient
) -> None:
    """`client` is the backend without it, on the same database."""
    camera = add_camera(client)["id"]
    add_note(notes[0], camera, keep=True)
    migrate(extensions=Extensions([]))
    assert client.get(f"{API}/notes").status_code == 404
    assert client.delete(f"{API}/cameras/{camera}").status_code == 204


def test_without_its_tables_it_is_not_used(client: TestClient, settings: Settings) -> None:
    extensions = Extensions([Notes])
    app = make_app(settings, installed=extensions, poll_seconds=3600)
    with TestClient(app, base_url=BASE_URL, headers=AUTH) as other:
        end = time.monotonic() + 10
        while extensions.all[0].state is State.STARTING and time.monotonic() < end:
            time.sleep(0.01)
        assert other.get(f"{API}/extensions").json()[0]["state"] == "failed"
        assert add_camera(other)
