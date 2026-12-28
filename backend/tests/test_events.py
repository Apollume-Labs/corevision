"""Live events, latest detections and metrics."""

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from starlette.websockets import WebSocketDisconnect

from app.api.origin import INTERNAL_PORT
from app.infrastructure.runtime_client import RuntimeFailed
from app.schemas.runtime import DetectionEvent
from app.services.live import MAX_WAITING, Live
from tests.fakes import FakeRuntime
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


def test_a_new_run_closes_the_websockets(client: TestClient, pipeline_id: int) -> None:
    """Track ids start again, so events of two runs must not come over one connection."""
    path = f"{SOCKETS}/{pipeline_id}/events"
    with client.websocket_connect(path) as old:
        client.post(f"{URL}/{pipeline_id}/stop")
        report(client, message(1, event(pipeline_id, frame_id=1)))
        assert old.receive_json()["frame_id"] == 1  # stopping alone does not close it
        client.post(f"{URL}/{pipeline_id}/start")
        with client.websocket_connect(path) as new:
            late, first = event(pipeline_id, frame_id=2), event(pipeline_id, frame_id=3)
            report(client, message(1, late), message(2, first))
            assert new.receive_json()["frame_id"] == 3
        with pytest.raises(WebSocketDisconnect) as closed:
            old.receive_text()
    assert (closed.value.code, closed.value.reason) == (4001, "new run")


def test_deleting_a_pipeline_closes_the_websockets(client: TestClient) -> None:
    pipeline_id = add_pipeline(client)["id"]
    with client.websocket_connect(f"{SOCKETS}/{pipeline_id}/events") as socket:
        assert client.delete(f"{URL}/{pipeline_id}").status_code == 204
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == 4404


def test_foreign_web_pages_get_no_events(client: TestClient, pipeline_id: int) -> None:
    headers = {"Origin": "http://evil.example"}
    path = f"{SOCKETS}/{pipeline_id}/events"
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, headers=headers):
        pass


def test_a_client_that_does_not_read_loses_only_its_own_oldest_events() -> None:
    async def run() -> None:
        live = Live()
        live.set_current(1, 1)
        with live.listen(1) as one, live.listen(1) as two:
            slow, fast = one.events, two.events
            for number in range(MAX_WAITING + 10):
                live.add_event(1, DetectionEvent.model_validate(event(1, frame_id=number)))
                assert json.loads(fast.get_nowait())["frame_id"] == number
            assert slow.qsize() == MAX_WAITING
            assert json.loads(slow.get_nowait())["frame_id"] == 10
        live.add_event(1, DetectionEvent.model_validate(event(1)))
        assert fast.qsize() == 0

    asyncio.run(run())


def test_nothing_of_a_new_run_reaches_an_old_listener() -> None:
    async def run() -> None:
        live = Live()
        live.set_current(1, 1)
        with live.listen(1) as old:
            await asyncio.to_thread(live.set_current, 1, 2)
            # Even before the event loop has told the listener.
            for run_id in (1, 2):
                live.add_event(run_id, DetectionEvent.model_validate(event(1)))
            assert old.events.empty()
            assert await asyncio.wait_for(old.ended, 1) == (4001, "new run")

    asyncio.run(run())


def test_reports_are_only_taken_on_the_internal_port(client: TestClient) -> None:
    body = {"runtime_instance": "x", "messages": []}
    assert client.post(REPORTS, json=body).status_code == 204
    outside = REPORTS.replace(f":{INTERNAL_PORT}", "")
    assert error_code(client.post(outside, json=body), 404) == "not_found"
    inside = f"http://backend:{INTERNAL_PORT}{API}/pipelines"
    assert error_code(client.get(inside), 404) == "not_found"
    assert "/internal" not in client.get("/openapi.json").text


def test_reports_have_limits(client: TestClient) -> None:
    def send(body: Any) -> int:
        headers = {"Content-Type": "application/json"}
        return client.post(REPORTS, content=body, headers=headers).status_code

    empty = b'{"messages": []}'
    limit = 2 * 1024 * 1024
    assert send(empty + b" " * (limit - len(empty))) == 204
    assert send(empty + b" " * (limit - len(empty) + 1)) == 413
    assert send(iter([empty, b" " * limit])) == 413  # without Content-Length
    for wrong in (0, 2**31):
        report(client, message(1, event(wrong)), expect=422)
        report(client, status_of(1, wrong, "RUNNING"), expect=422)
        cameras = [{"camera_id": wrong, "online": True}]
        report(client, status_of(1, 1, "RUNNING", cameras=cameras), expect=422)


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
        "display_min_score": None,
        "display_follow": None,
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
        display_min_score=0.5,
    )
    report(client, running)
    assert client.get(path).json() == {
        "fps_per_camera": {"1": 25.0, "2": 0.0},
        "avg_inference_latency_ms": 23.5,
        "frames_dropped": 4,
        "pipeline_uptime_seconds": 61,
        "display_min_score": 0.5,
        "display_follow": None,
        "last_error": None,
    }
    assert samples(client) >= {
        ("corevision_pipeline_state", "RUNNING", 1.0),
        ("corevision_pipeline_state", "ERROR", 0.0),
        ("corevision_camera_fps", "1", 25.0),
        ("corevision_camera_fps", "2", 0.0),
        ("corevision_pipeline_inference_latency_seconds", None, 0.0235),
        ("corevision_pipeline_frames_dropped_total", None, 4.0),
        ("corevision_pipeline_uptime_seconds", None, 61.0),
    }
    report(client, status_of(pipeline_id, 1, "ERROR", last_error="Triton stopped."))
    assert client.get(path).json() == nothing | {"last_error": "Triton stopped."}
    assert {name for name, *_ in samples(client)} == {"corevision_pipeline_state"}


def test_display_threshold(client: TestClient, runtime: FakeRuntime) -> None:
    pipeline_id = int(add_pipeline(client, threshold=0.4)["id"])
    path = f"{URL}/{pipeline_id}/display"
    assert error_code(client.put(f"{URL}/9/display", json={"min_score": 0.7}), 404)
    client.post(f"{URL}/{pipeline_id}/start")
    assert error_code(client.put(path, json={"min_score": 0.7}), 409) == "invalid_state"
    report(client, status_of(pipeline_id, 1, "RUNNING", display_min_score=0.4))
    for score in (0.39, 1.01, -1, None, "NaN"):
        assert client.put(path, json={"min_score": score}).status_code == 422
    assert runtime.displays == []
    assert client.put(path, json={"min_score": 0.4}).status_code == 200
    assert client.put(path, json={"min_score": 0.7}).json() == {
        "min_score": 0.7,
        "follow": None,
    }
    assert runtime.displays == [
        (pipeline_id, 1, {"min_score": 0.4}),
        (pipeline_id, 1, {"min_score": 0.7}),
    ]
    assert client.get(f"{URL}/{pipeline_id}/metrics").json()["display_min_score"] == 0.7
    runtime.error = RuntimeFailed("no")
    assert error_code(client.put(path, json={"min_score": 0.8}), 502) == "runtime_failed"
    assert client.get(f"{URL}/{pipeline_id}/metrics").json()["display_min_score"] == 0.7


def samples(client: TestClient) -> set[tuple[str, str | None, float]]:
    text = client.get("/metrics").text
    assert "rtsp" not in text
    return {
        (s.name, s.labels.get("state") or s.labels.get("camera_id"), s.value)
        for family in text_string_to_metric_families(text)
        for s in family.samples
    }


def test_follow_an_object(client: TestClient, runtime: FakeRuntime) -> None:
    pipeline = add_pipeline(client, threshold=0.4)
    path = f"{URL}/{pipeline['id']}/display"
    client.post(f"{URL}/{pipeline['id']}/start")
    report(client, status_of(pipeline["id"], 1, "RUNNING", display_min_score=0.6))
    follow = {"camera_id": pipeline["camera_ids"][0], "track_id": 5}
    other = {"camera_id": 99, "track_id": 5}
    assert error_code(client.put(path, json={"follow": other}), 422) == "camera_not_used"
    assert client.put(path, json={"follow": {"camera_id": 1}}).status_code == 422
    # What is left out stays as it is.
    assert client.put(path, json={"follow": follow}).json() == {"min_score": 0.6, "follow": follow}
    assert client.put(path, json={"min_score": 0.7}).json() == {"min_score": 0.7, "follow": follow}
    metrics = client.get(f"{URL}/{pipeline['id']}/metrics").json()
    assert (metrics["display_min_score"], metrics["display_follow"]) == (0.7, follow)
    assert client.put(path, json={"follow": None}).json() == {"min_score": 0.7, "follow": None}
    changes = [changes for _, _, changes in runtime.displays]
    assert changes == [{"follow": follow}, {"min_score": 0.7}, {"follow": None}]
