import io
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.core.logging import JsonFormatter
from tests.fakes import FakeChecker
from tests.helpers import API, AUTH, BASE_URL, add_camera, error_code, make_app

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
    headers = {"Content-Type": "application/json"}
    response = client.post(f"{API}/cameras", content=b"{", headers=headers)
    assert error_code(response, 422) == "validation_error"
    assert response.json()["error"]["message"] == "The request body is not valid JSON."


def test_unhandled_error_hides_the_cause_and_logs_it(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    @app.get("/api/boom")
    def boom() -> None:
        raise RuntimeError(f"secret detail {SECRET_URL}")

    logs = capture_logs()
    response = client.get("/api/boom")
    assert error_code(response, 500) == "internal_error"
    assert "secret detail" not in response.text
    entries = [json.loads(line) for line in logs.getvalue().splitlines()]
    failure = next(e for e in entries if e["level"] == "ERROR")
    assert "secret detail" in failure["exception"]
    assert failure["request_id"] == response.json()["request_id"]
    assert "S3cretX" not in json.dumps(entries)


def test_database_down_is_503_without_sql(settings: Settings) -> None:
    url = SecretStr("postgresql://user:S3cretX@127.0.0.1:1/none")
    client = TestClient(
        make_app(settings.model_copy(update={"database_url": url})), base_url=BASE_URL, headers=AUTH
    )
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
    app = make_app(settings.model_copy(update=quick_noisy))
    logs = capture_logs()
    with TestClient(app, base_url=BASE_URL, headers=AUTH) as noisy:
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
    assert "/health/live" not in logs.getvalue().replace("http://localhost/health/live", "")


def test_the_database_log_never_holds_a_password(client: TestClient, engine: Engine) -> None:
    """PostgreSQL logs the text of failed statements, so values must travel separately."""
    add_camera(client, "Taken")
    password = uuid4().hex  # the log can hold earlier runs
    body = {"name": "Taken", "rtsp_url": f"rtsp://user:{password}@192.168.1.10/s"}
    assert error_code(client.post(f"{API}/cameras", json=body), 409) == "name_taken"
    with engine.connect() as connection:
        log = connection.scalar(text("SELECT pg_read_file(pg_current_logfile())"))
    assert "ix_cameras_name" in log
    assert password not in log


def test_life_sign_while_every_worker_thread_is_busy(
    client: TestClient, checker: FakeChecker
) -> None:
    release = threading.Event()
    checker.before_answer = lambda _: release.wait(10)
    body = {"rtsp_url": "rtsp://192.168.1.10/live"}
    with ThreadPoolExecutor(60) as pool:
        for i in range(60):
            pool.submit(client.post, f"{API}/cameras", json=body | {"name": f"c{i}"})
        time.sleep(1)
        started = time.monotonic()
        try:
            assert client.get("/health/live").status_code == 200
            assert client.get("/health").status_code == 200
            assert time.monotonic() - started < 1
        finally:
            release.set()


def test_foreign_hosts_and_origins_are_refused(client: TestClient) -> None:
    def ask(**headers: str) -> Any:
        return client.post(f"{API}/cameras/1/check", headers=headers)

    assert error_code(ask(Host="evil.example"), 400) == "host_not_allowed"
    for origin in ("http://evil.example", "null", "http://localhost:3000"):
        assert error_code(ask(Origin=origin), 403) == "origin_not_allowed"
    for headers in ({}, {"Origin": BASE_URL}, {"Host": "127.0.0.1:8000"}):
        assert error_code(ask(**headers), 404) == "camera_not_found"
    for own in ("localhost:8000", "localhost:9000"):  # .env can choose the port
        same = ask(Host=own, Origin=f"http://{own}")
        assert error_code(same, 404) == "camera_not_found"
    other = ask(Host="localhost:9000", Origin="http://localhost:8000")
    assert error_code(other, 403) == "origin_not_allowed"


def test_configured_origin_is_allowed(settings: Settings) -> None:
    allowed = settings.model_copy(update={"allowed_origins": ("http://localhost:5173",)})
    client = TestClient(make_app(allowed), base_url=BASE_URL, headers=AUTH)
    for origin, status in (("http://localhost:5173", 200), ("http://localhost:5174", 403)):
        assert client.get("/health", headers={"Origin": origin}).status_code == status


def test_websockets_from_foreign_origins_are_refused(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    @app.websocket("/ws/echo")
    async def echo(socket: WebSocket) -> None:
        await socket.accept()
        await socket.send_text("hello")
        await socket.close()

    own = {"Host": "localhost", "Origin": BASE_URL}
    with client.websocket_connect("/ws/echo", headers=own) as socket:
        assert socket.receive_text() == "hello"
    for headers in (own | {"Origin": "http://evil.example"}, {"Host": "evil.example"}):
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/ws/echo", headers=headers),
        ):
            pass


def test_life_sign_does_not_depend_on_the_allowed_hosts(settings: Settings) -> None:
    custom = settings.model_copy(update={"allowed_hosts": ("nightglass.lan",)})
    client = TestClient(make_app(custom), base_url="http://nightglass.lan", headers=AUTH)
    assert client.get("/health").status_code == 200
    for host in ("127.0.0.1:8000", "localhost", "[::1]:8000"):
        assert client.get("/health/live", headers={"Host": host}).status_code == 200
    assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400


def test_secrets_in_the_wrong_place_are_not_repeated(client: TestClient) -> None:
    logs = capture_logs()
    body = {"name": "a", "rtsp_url": SECRET_URL, "rtsp://u:S3cretX@h/s": 1, "S3cret-X!": 1}
    response = client.post(f"{API}/cameras", json=body)
    assert error_code(response, 422) == "validation_error"
    assert "S3cret" not in response.text
    client.get(f"{API}/cameras/u:S3cretE@h/s")
    client.get(f"{API}/cameras/S3cretE")
    client.get(f"{API}/cameras/7")
    entries = [json.loads(line) for line in logs.getvalue().splitlines()]
    paths = [e["path"] for e in entries if e["logger"] != "httpx" and "path" in e]
    camera = f"{API}/cameras/{{camera_id}}"
    assert paths == [f"{API}/cameras", "(unknown)", camera, camera]
