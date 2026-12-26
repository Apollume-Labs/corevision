from fastapi.testclient import TestClient

from tests.fakes import FakeTriton
from tests.helpers import error_code


def test_health(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/health/live").json() == {"status": "alive"}
    assert client.get("/health/triton").json()["status"] == "healthy"


def test_triton_down_is_reported_and_does_not_block(client: TestClient, triton: FakeTriton) -> None:
    assert client.get("/health/ready").json() == {
        "status": "ready",
        "database": "available",
        "triton": "available",
    }
    triton.up = False
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["triton"] == "unavailable"
    assert client.get("/health").status_code == 200
    assert error_code(client.get("/health/triton"), 503) == "triton_unavailable"
