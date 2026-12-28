import logging
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from corevision_runtime.api import MAX_BODY, create_app
from corevision_runtime.contract import Start
from corevision_runtime.reports import Outbox
from corevision_runtime.supervisor import Supervisor
from tests.conftest import PASSWORD, FakeEngine, request


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(Supervisor(FakeEngine(), Outbox()))) as client:
        yield client


def test_start_list_stop(client: TestClient) -> None:
    started = client.post("/v1/pipelines", json=request(run_id=2))
    assert started.status_code == 202
    assert PASSWORD not in started.text
    listed = client.get("/v1/pipelines").json()
    assert [p["run_id"] for p in listed["pipelines"]] == [2]
    assert listed["runtime_instance"] == client.get("/health").json()["runtime_instance"]
    old = client.post("/v1/pipelines", json=request(run_id=1))
    assert old.status_code == 409
    assert old.json()["code"] == "run_stopped"
    assert old.json()["details"] == {"run_id": 2}
    stopped = client.post("/v1/pipelines/1/stop", json={"run_id": 2})
    assert (stopped.status_code, stopped.json()["state"]) == (200, "STOPPED")


def test_labels(tmp_path: Path) -> None:
    (tmp_path / "ppe.txt").write_text("helmet\nvest\n")
    supervisor = Supervisor(FakeEngine(labels=tmp_path), Outbox())
    with TestClient(create_app(supervisor)) as client:
        assert client.get("/v1/labels").json()["classes"][:2] == ["person", "bicycle"]
        own = client.get("/v1/labels", params={"file": "ppe.txt"})
        assert (own.status_code, own.json()) == (200, {"classes": ["helmet", "vest"]})
        for name in ("", "../ppe.txt", "/etc/passwd", "missing.txt"):
            answer = client.get("/v1/labels", params={"file": name})
            assert (answer.status_code, answer.json()["code"]) == (422, "labels_not_found")
        too_long = client.get("/v1/labels", params={"file": "x" * 256})
        assert (too_long.status_code, too_long.json()["code"]) == (422, "invalid_request")


def test_display(client: TestClient) -> None:
    client.post("/v1/pipelines", json=request())
    for _ in range(500):
        [status] = client.get("/v1/pipelines").json()["pipelines"]
        if status["state"] == "RUNNING":
            break
        time.sleep(0.02)
    path = "/v1/pipelines/1/display"
    answer = client.post(path, json={"run_id": 1, "min_score": 0.8})
    assert (answer.status_code, answer.json()["display_min_score"]) == (200, 0.8)
    assert client.post(path, json={"run_id": 2, "min_score": 0.8}).status_code == 409
    assert client.post(path, json={"run_id": 1, "min_score": 1.1}).status_code == 422
    follow = {"camera_id": 3, "track_id": 5}
    answer = client.post(path, json={"run_id": 1, "follow": follow}).json()
    assert (answer["display_min_score"], answer["display_follow"]) == (0.8, follow)
    assert client.post(path, json={"run_id": 1, "follow": {"camera_id": 1}}).status_code == 422
    other = {"camera_id": 99, "track_id": 5}
    assert client.post(path, json={"run_id": 1, "follow": other}).status_code == 422
    answer = client.post(path, json={"run_id": 1, "follow": None}).json()
    assert (answer["display_min_score"], answer["display_follow"]) == (0.8, None)


@pytest.mark.parametrize(
    "changes",
    [
        {"run_id": 0},
        {"run_id": "8cb08b90-7e90-4e24-8333-2eb3864334f9"},
        {"infer_config": "infer_config {}"},
        {"cameras": []},
        {"cameras": [{"id": 1, "rtsp_url": f"http://user:{PASSWORD}@host/"}]},
        {"cameras": [{"id": 1, "rtsp_url": f"rtsp://user:{PASSWORD}@host/\n"}]},
        {"model": {"triton_model_name": 'x" }', "triton_model_version": "1"}},
        {"model": {"triton_model_name": "x\n", "triton_model_version": "1"}},
        {"model": {"triton_model_name": "x", "triton_model_version": "1 }"}},
    ],
)
def test_bad_requests_are_refused_without_showing_passwords(
    client: TestClient, changes: dict[str, object]
) -> None:
    answer = client.post("/v1/pipelines", json=request() | changes)
    assert (answer.status_code, answer.json()["code"]) == (422, "invalid_request")
    assert PASSWORD not in answer.text
    assert client.get("/v1/pipelines").json()["pipelines"] == []


def test_broken_json_is_refused_without_showing_it(client: TestClient) -> None:
    answer = client.post(
        "/v1/pipelines",
        content=f'{{"rtsp://user:{PASSWORD}@host',
        headers={"Content-Type": "application/json"},
    )
    assert (answer.status_code, answer.json()["code"]) == (422, "invalid_request")
    assert PASSWORD not in answer.text


def test_large_requests_are_refused(client: TestClient) -> None:
    def parts() -> Iterator[bytes]:  # sent without a length
        for _ in range(MAX_BODY // 1000 + 2):
            yield b" " * 1000

    for content in (b" " * (MAX_BODY + 1), parts()):
        answer = client.post("/v1/pipelines", content=content)
        assert (answer.status_code, answer.json()["code"]) == (413, "request_too_large")


def test_the_largest_valid_request_fits() -> None:
    url = "rtsp://" + "a" * 2041
    start = request(cameras=[{"id": 2**63 - 1, "rtsp_url": url} for _ in range(64)])
    assert len(Start.model_validate(start).model_dump_json()) < MAX_BODY


def test_request_text_does_not_hold_the_password() -> None:
    assert PASSWORD not in repr(Start.model_validate(request()))


def test_logs_hold_no_password(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    client.post("/v1/pipelines", json=request())
    client.post("/v1/pipelines/1/stop", json={"run_id": 1})
    assert caplog.records
    assert PASSWORD not in caplog.text
