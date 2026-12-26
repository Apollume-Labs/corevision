"""Live events, latest detections and metrics."""

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from starlette.websockets import WebSocketDisconnect

from app.api.origin import INTERNAL_PORT
from app.schemas.runtime import DetectionEvent
from app.services.live import MAX_WAITING, Live
from tests.helpers import API, REPORTS, add_camera, add_pipeline, error_code, report, status_of

URL = f"{API}/pipelines"
SOCKETS = "ws://localhost/ws/pipelines"


def event(pipeline_id: int, camera_id: int = 1, frame_id: int = 1) -> dict[str, Any]:
    return {
        "pipeline_id": pipeline_id,
        "camera_id": camera_id,
        "ts": 1798319271.772,
        "frame_id": frame_id,
        "frame_width": 1280,
        "frame_height": 720,
        "detections": [
            {"xyxy": [225.5, 2.0, 1258.5, 706.4], "score": 0.95, "class": "bus", "track_id": None}
        ],
    }


def message(run_id: int, event: dict[str, Any]) -> dict[str, Any]:
    return {"type": "detections", "run_id": run_id, "event": event}


@pytest.fixture
def pipeline_id(client: TestClient) -> int:
    pipeline_id = int(add_pipeline(client)["id"])
    client.post(f"{URL}/{pipeline_id}/start")
    return pipeline_id


def test_latest_detections(client: TestClient, pipeline_id: int) -> None:
    path = f"{URL}/{pipeline_id}/detections/latest"
    assert client.get(path).json() == []
    first, second, other = event(pipeline_id, 2, 1), event(pipeline_id, 2, 2), event(pipeline_id, 1)
    report(client, *(message(1, e) for e in (first, second, other)))
    assert client.get(path).json() == [other, second]
    client.post(f"{URL}/{pipeline_id}/restart")
    report(client, message(1, first))  # of the run before
    assert client.get(path).json() == []


def test_unknown_pipeline(client: TestClient) -> None:
    for name in ("detections/latest", "metrics"):
        assert error_code(client.get(f"{URL}/9/{name}"), 404) == "pipeline_not_found"
    with (
        client.websocket_connect(f"{SOCKETS}/9/events") as socket,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        socket.receive_text()
    assert (closed.value.code, closed.value.reason) == (4404, "Pipeline 9 does not exist.")


def test_events_arrive_over_the_websocket(client: TestClient, pipeline_id: int) -> None:
    path = f"{SOCKETS}/{pipeline_id}/events"
    with client.websocket_connect(path) as one, client.websocket_connect(path) as two:
        report(client, message(1, event(pipeline_id)), message(1, event(77)))
        assert one.receive_json() == event(pipeline_id)
        one.close()
        report(client, message(1, event(pipeline_id, frame_id=2)))
        assert [two.receive_json()["frame_id"] for _ in range(2)] == [1, 2]
        client.post(f"{URL}/{pipeline_id}/restart")
        report(client, message(1, event(pipeline_id)), message(2, event(pipeline_id, frame_id=3)))
        assert two.receive_json()["frame_id"] == 3


def test_foreign_web_pages_get_no_events(client: TestClient, pipeline_id: int) -> None:
    headers = {"Origin": "http://evil.example"}
    path = f"{SOCKETS}/{pipeline_id}/events"
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, headers=headers):
        pass


def test_a_client_that_does_not_read_loses_only_its_own_oldest_events() -> None:
    async def run() -> None:
        live = Live()
        live.set_current(1, 1)
        with live.listen(1) as slow, live.listen(1) as fast:
            for number in range(MAX_WAITING + 10):
                live.add_event(1, DetectionEvent.model_validate(event(1, frame_id=number)))
                assert json.loads(fast.get_nowait())["frame_id"] == number
            assert slow.qsize() == MAX_WAITING
            assert json.loads(slow.get_nowait())["frame_id"] == 10
        live.add_event(1, DetectionEvent.model_validate(event(1)))
        assert fast.qsize() == 0

    asyncio.run(run())


def test_reports_are_only_taken_on_the_internal_port(client: TestClient) -> None:
    body = {"runtime_instance": "x", "messages": []}
    assert client.post(REPORTS, json=body).status_code == 204
    outside = REPORTS.replace(f":{INTERNAL_PORT}", "")
    assert error_code(client.post(outside, json=body), 404) == "not_found"
    inside = f"http://backend:{INTERNAL_PORT}{API}/pipelines"
    assert error_code(client.get(inside), 404) == "not_found"
    assert "/internal" not in client.get("/openapi.json").text


def test_metrics(client: TestClient) -> None:
    cameras = [
        add_camera(client, name, rtsp_url=f"rtsp://u:S3cretX@192.168.1.{i}/s")["id"]
        for i, name in enumerate(("one", "two"), 1)
    ]
    pipeline_id = int(add_pipeline(client, camera_ids=cameras)["id"])
    path = f"{URL}/{pipeline_id}/metrics"
    nothing = {
        "fps_per_camera": None,
        "avg_inference_latency_ms": None,
        "frames_dropped": None,
        "pipeline_uptime_seconds": None,
        "last_error": None,
    }
    assert client.get(path).json() == nothing
    client.post(f"{URL}/{pipeline_id}/start")
    running = status_of(
        pipeline_id,
        1,
        "RUNNING",
        cameras=[
            {"camera_id": cameras[0], "online": True, "fps": 25.0},
            {"camera_id": cameras[1], "online": False, "reason": "cannot connect", "fps": 0.0},
        ],
        metrics={
            "avg_inference_latency_ms": 23.5,
            "frames_dropped": 4,
            "pipeline_uptime_seconds": 61,
        },
    )
    report(client, running)
    assert client.get(path).json() == {
        "fps_per_camera": {"1": 25.0, "2": 0.0},
        "avg_inference_latency_ms": 23.5,
        "frames_dropped": 4,
        "pipeline_uptime_seconds": 61,
        "last_error": None,
    }
    assert samples(client) >= {
        ("nightglass_pipeline_state", "RUNNING", 1.0),
        ("nightglass_pipeline_state", "ERROR", 0.0),
        ("nightglass_camera_fps", "1", 25.0),
        ("nightglass_camera_fps", "2", 0.0),
        ("nightglass_pipeline_inference_latency_seconds", None, 0.0235),
        ("nightglass_pipeline_frames_dropped_total", None, 4.0),
        ("nightglass_pipeline_uptime_seconds", None, 61.0),
    }
    report(client, status_of(pipeline_id, 1, "ERROR", last_error="Triton stopped."))
    assert client.get(path).json() == nothing | {"last_error": "Triton stopped."}
    assert {name for name, *_ in samples(client)} == {"nightglass_pipeline_state"}


def samples(client: TestClient) -> set[tuple[str, str | None, float]]:
    text = client.get("/metrics").text
    assert "rtsp" not in text
    return {
        (s.name, s.labels.get("state") or s.labels.get("camera_id"), s.value)
        for family in text_string_to_metric_families(text)
        for s in family.samples
    }
