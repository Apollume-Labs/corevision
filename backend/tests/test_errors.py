import io
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.main import create_app
from tests.helpers import API, error_code

SECRET_URL = "rtsp://user:S3cretX@192.168.1.10/s"


def capture_logs() -> io.StringIO:
    """What the application writes from now on."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler) and isinstance(
            handler.formatter, JsonFormatter
        ):
            handler.setStream(buffer := io.StringIO())
            return buffer
    raise AssertionError("JSON logging is not configured")


def test_request_id_is_returned_and_can_be_supplied(client: TestClient) -> None:
    generated = client.get("/health").headers["X-Request-ID"]
    assert len(generated) == 32
    response = client.get(f"{API}/cameras/1", headers={"X-Request-ID": "abc-1"})
    assert error_code(response, 404) == "camera_not_found"
    assert response.json()["request_id"] == "abc-1"


@pytest.mark.parametrize("value", ["a b", "x" * 65, '"}\\'])
def test_unsafe_request_id_is_replaced(client: TestClient, value: str) -> None:
    assert client.get("/health", headers={"X-Request-ID": value}).headers["X-Request-ID"] != value


def test_unknown_path_and_method(client: TestClient) -> None:
    assert error_code(client.get("/nope"), 404) == "not_found"
    assert error_code(client.put(f"{API}/cameras"), 405) == "method_not_allowed"


def test_validation_error_names_the_field_and_not_the_value(client: TestClient) -> None:
    response = client.post(f"{API}/cameras", json={"name": "a", "rtsp_url": SECRET_URL + " x"})
    assert error_code(response, 422) == "validation_error"
    assert response.json()["error"]["details"]["fields"][0]["field"] == "rtsp_url"
    assert "S3cretX" not in response.text


def test_broken_json(client: TestClient) -> None:
    response = client.post(f"{API}/cameras", content=b"{")
    assert error_code(response, 422) == "validation_error"


def test_unhandled_error_hides_the_cause_and_logs_it(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError(f"secret detail {SECRET_URL}")

    logs = capture_logs()
    response = client.get("/boom")
    assert error_code(response, 500) == "internal_error"
    assert "secret detail" not in response.text
    entries = [json.loads(line) for line in logs.getvalue().splitlines()]
    failure = next(e for e in entries if e["level"] == "ERROR")
    assert "secret detail" in failure["exception"]
    assert failure["request_id"] == response.json()["request_id"]
    assert "S3cretX" not in json.dumps(entries)


def test_database_down_is_503_without_sql(settings: Settings) -> None:
    url = SecretStr("postgresql://user:S3cretX@127.0.0.1:1/none")
    client = TestClient(create_app(settings.model_copy(update={"database_url": url})))
    response = client.get(f"{API}/cameras")
    assert error_code(response, 503) == "database_unavailable"
    assert "SELECT" not in response.text
    assert client.get("/health/live").status_code == 200
    assert error_code(client.get("/health/ready"), 503) == "database_unavailable"


def test_requests_are_logged_as_json(client: TestClient) -> None:
    logs = capture_logs()
    client.get(f"{API}/cameras", params={"search": "hidden"})
    out = logs.getvalue()
    entries = [e for e in map(json.loads, out.splitlines()) if e["logger"] != "httpx"]
    entry = next(e for e in entries if e.get("path"))
    assert (entry["method"], entry["path"], entry["status"]) == ("GET", f"{API}/cameras", 200)
    assert "hidden" not in json.dumps(entries)


def test_passwords_never_reach_logs_or_responses(client: TestClient, settings: Settings) -> None:
    quick_noisy = {"log_level": "DEBUG", "sql_echo": True, "camera_check_timeout_seconds": 0.5}
    app = create_app(settings.model_copy(update=quick_noisy))
    logs = capture_logs()
    with TestClient(app) as noisy:
        body = {"name": "a", "rtsp_url": "rtsp://user:S3cretX@192.0.2.1/s"}
        texts = [noisy.post(f"{API}/cameras", json=body).text]
        body["rtsp_url"] = "rtsp://user:S3cretX@10.255.255.1:1/s"
        texts.append(noisy.post(f"{API}/cameras", json=body).text)
        texts.append(noisy.post(f"{API}/cameras", json=body).text)
        texts.append(noisy.get(f"{API}/cameras").text)
    out = logs.getvalue()
    assert "INSERT INTO cameras" in out
    assert "S3cretX" not in out
    assert "S3cretX" not in "".join(texts)


def test_the_server_access_log_is_off(client: TestClient) -> None:
    """It repeats every request, with the query string."""
    logs = capture_logs()
    logging.getLogger("uvicorn.access").info("GET /api/v1/cameras?search=hidden")
    client.get("/health/live")
    assert "hidden" not in logs.getvalue()
    assert "/health/live" not in logs.getvalue().replace("http://testserver/health/live", "")
