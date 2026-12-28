import subprocess
import sys
import time
from collections.abc import Iterator

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

from alembic import command
from app.core.config import Settings
from app.infrastructure.database import make_engine
from app.migrate import ALEMBIC_INI, migrate

INITIAL = "3c9844875b64"


@pytest.fixture
def empty_database(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    admin = make_engine(settings).execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS migration_test WITH (FORCE)"))
        connection.execute(text("CREATE DATABASE migration_test"))
    url = make_url(settings.database_url.get_secret_value()).set(
        drivername="postgresql+psycopg", database="migration_test"
    )
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    engine = create_engine(url)
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE migration_test WITH (FORCE)"))
    admin.dispose()


def rows(engine: Engine, sql: str) -> list[tuple[object, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(sql))]


def test_existing_data_survives_upgrade_and_downgrade(empty_database: Engine) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, INITIAL)
    with empty_database.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO cameras (name, rtsp_url, enabled)
                VALUES ('one', 'rtsp://a/1', true), ('two', 'rtsp://a/2', true);
                INSERT INTO models (name, triton_model_name, triton_model_version, task)
                VALUES ('m', 'm', '1', 'detector');
                INSERT INTO pipelines
                    (name, camera_ids, model_id, batch_size, output_rtsp_port, state)
                VALUES
                    ('a', '[2, 1]', 1, 2, 8554, 'RUNNING'),
                    ('b', '[1, 1, 9]', 7, 4, 8554, 'CREATED'),
                    ('c', '[]', 1, NULL, NULL, 'STOPPED'),
                    ('d', '[1]', 1, 1, 80, 'ERROR');
                """
            )
        )
    command.upgrade(config, "head")
    # Nothing ever ran before this version, so an active state was never true.
    assert rows(
        empty_database,
        "SELECT name, model_id, missing_model, batch_size, output_rtsp_port, state, threshold"
        " FROM pipelines ORDER BY id",
    ) == [
        ("a", 1, None, None, 8554, "STOPPED", 0.5),
        ("b", None, "id 7", 4, 8555, "CREATED", 0.5),
        ("c", 1, None, None, 8556, "STOPPED", 0.5),
        ("d", 1, None, None, 8557, "ERROR", 0.5),
    ]
    links = "SELECT pipeline_id, position, camera_id, missing_camera FROM pipeline_cameras"
    assert rows(empty_database, links + " ORDER BY 1, 2") == [
        (1, 0, 2, None),
        (1, 1, 1, None),
        (2, 0, 1, None),
        (2, 1, None, "id 9"),
        (4, 0, 1, None),
    ]
    assert rows(empty_database, "SELECT DISTINCT status FROM cameras") == [("unknown",)]

    command.downgrade(config, INITIAL)
    old = "SELECT name, camera_ids::text, model_id, batch_size FROM pipelines ORDER BY id"
    assert rows(empty_database, old) == [
        ("a", "[2, 1]", 1, 2),
        ("b", "[1, 0]", 0, 4),
        ("c", "[]", 1, None),
        ("d", "[1]", 1, 1),
    ]
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_models_and_migrations_agree(empty_database: Engine) -> None:
    migrate()
    migrate()
    command.check(Config(ALEMBIC_INI))


def test_migrate_gives_up_with_an_error_when_there_is_no_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:S3cretX@127.0.0.1:1/none")
    code = "from app.migrate import migrate; migrate(wait_seconds=1)"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode != 0
    assert "S3cretX" not in result.stdout + result.stderr


def test_migrate_stops_at_once_when_the_server_refuses(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = make_url(settings.database_url.get_secret_value()).set(password="S3cretX")
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "app.migrate"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode != 0
    assert time.monotonic() - started < 10
    assert "password authentication failed" in result.stdout
    assert "keeps the POSTGRES_PASSWORD of its first start" in result.stdout
    assert "S3cretX" not in result.stdout + result.stderr


def test_gaps_left_by_deleted_cameras_survive_a_downgrade(empty_database: Engine) -> None:
    config = Config(ALEMBIC_INI)
    command.upgrade(config, "head")
    with empty_database.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO cameras (name, rtsp_url, enabled) VALUES ('one', 'rtsp://a/1', true);
                INSERT INTO pipelines
                    (name, infer_interval, threshold, tracker_enabled, output_rtsp_port,
                     width, height, state)
                VALUES ('p', 0, 0.5, true, 8601, 1280, 720, 'STOPPED');
                INSERT INTO pipeline_cameras VALUES
                    (1, 0, NULL, 'Gate'), (1, 1, 1, NULL), (1, 2, NULL, 'Yard');
                """
            )
        )
    command.downgrade(config, INITIAL)
    assert rows(empty_database, "SELECT camera_ids::text FROM pipelines") == [("[0, 1, 0]",)]
    command.upgrade(config, "head")
    links = "SELECT position, camera_id, missing_camera FROM pipeline_cameras ORDER BY position"
    assert rows(empty_database, links) == [(0, None, "id 0"), (1, 1, None), (2, None, "id 0")]
