import time

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.infrastructure.runtime_client import RuntimeUnavailable
from tests.fakes import FakeRuntime, FakeTriton
from tests.helpers import AUTH, BASE_URL, error_code, make_app


def test_health(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/health/live").json() == {"status": "alive"}
    assert client.get("/health/triton").json()["status"] == "healthy"


def test_triton_down_is_reported_and_does_not_block(client: TestClient, triton: FakeTriton) -> None:
    ready = client.get("/health/ready").json()
    assert ready.pop("runtime") in ("available", "unavailable")
    assert ready.pop("version")
    assert ready == {
        "status": "ready",
        "database": "available",
        "triton": "available",
    }
    triton.up = False
    without = client.get("/health/ready")
    assert without.status_code == 200
    assert without.json()["triton"] == "unavailable"
    assert client.get("/health").status_code == 200
    assert error_code(client.get("/health/triton"), 503) == "triton_unavailable"


def test_the_runtime_is_reported_and_does_not_block(
    settings: Settings, client: TestClient, runtime: FakeRuntime
) -> None:
    def ready_until(expected: str) -> bool:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            response = other.get("/health/ready")
            assert response.status_code == 200
            if response.json()["runtime"] == expected:
                return True
            time.sleep(0.02)
        return False

    app = make_app(settings, triton=FakeTriton(), runtime=runtime, poll_seconds=0.02)
    with TestClient(app, base_url=BASE_URL, headers=AUTH) as other:
        assert ready_until("available")
        runtime.error = RuntimeUnavailable("gone")
        assert ready_until("unavailable")
