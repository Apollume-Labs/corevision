import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url

from app.core.config import Settings, load_settings
from app.infrastructure.database import make_engine
from app.main import create_app
from app.migrate import migrate
from tests.fakes import FakeChecker, FakeRuntime, FakeTriton
from tests.helpers import BASE_URL


@pytest.fixture(scope="session")
def settings() -> Settings:
    if "test" not in (make_url(os.environ["DATABASE_URL"]).database or ""):
        pytest.exit("The tests empty the database: its name must contain 'test'", returncode=2)
    migrate()
    return load_settings()


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Iterator[Engine]:
    engine = make_engine(settings)
    yield engine
    engine.dispose()


@pytest.fixture
def checker() -> FakeChecker:
    return FakeChecker()


@pytest.fixture
def triton() -> FakeTriton:
    return FakeTriton()


@pytest.fixture
def runtime() -> FakeRuntime:
    return FakeRuntime()


@pytest.fixture
def client(
    settings: Settings,
    engine: Engine,
    checker: FakeChecker,
    triton: FakeTriton,
    runtime: FakeRuntime,
) -> Iterator[TestClient]:
    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE cameras, models, pipelines, pipeline_cameras RESTART IDENTITY CASCADE")
        )
    app = create_app(settings, checker=checker, triton=triton, runtime=runtime, poll_seconds=3600)
    with TestClient(app, base_url=BASE_URL) as client:
        yield client
