"""Against a small HTTP server that answers like docs/adr/0003."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from app.infrastructure.runtime_client import (
    CameraSource,
    HttpRuntimeClient,
    PipelineSpec,
    RuntimeFailed,
    RuntimeUnavailable,
)

SPEC = PipelineSpec(
    pipeline_id=1,
    run_id=7,
    name="Entrance",
    cameras=(CameraSource(3, "Gate", "rtsp://u:S3cretX@192.168.1.20/s"),),
    triton_model_name="yolox_s",
    triton_model_version="1",
    labels_file=None,
    input_shape="640x640",
    parser_type="yolox",
    batch_size=1,
    infer_interval=0,
    threshold=0.5,
    tracker_enabled=True,
    output_rtsp_port=8601,
    width=1280,
    height=720,
)


class Server:
    def __init__(self) -> None:
        self.answer: tuple[int, Any] = (202, {})
        self.requests: list[tuple[str, str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_request(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.requests.append((self.command, self.path, json.loads(body or "null")))
                status, answer = outer.answer
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = handle_request

            def log_message(self, *_: Any) -> None:
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    yield server
    server.http.shutdown()
    server.http.server_close()


def test_requests_have_the_agreed_form(server: Server) -> None:
    client = HttpRuntimeClient(server.url)
    client.start(SPEC)
    client.stop(1, 7)
    client.set_display(1, 7, {"min_score": 0.7})
    assert server.requests == [
        (
            "POST",
            "/v1/pipelines",
            {
                "pipeline_id": 1,
                "run_id": 7,
                "model": {
                    "triton_model_name": "yolox_s",
                    "triton_model_version": "1",
                    "parser_type": "yolox",
                    "labels_file": None,
                    "input_shape": "640x640",
                },
                "cameras": [{"id": 3, "rtsp_url": "rtsp://u:S3cretX@192.168.1.20/s"}],
                "settings": {
                    "batch_size": 1,
                    "infer_interval": 0,
                    "threshold": 0.5,
                    "tracker_enabled": True,
                    "output_rtsp_port": 8601,
                    "width": 1280,
                    "height": 720,
                },
            },
        ),
        ("POST", "/v1/pipelines/1/stop", {"run_id": 7}),
        ("POST", "/v1/pipelines/1/display", {"run_id": 7, "min_score": 0.7}),
    ]


def test_labels(server: Server) -> None:
    client = HttpRuntimeClient(server.url)
    server.answer = (200, {"classes": ["person"]})
    assert client.labels(None) == ["person"]
    client.labels("a.txt")
    assert [path for _, path, _ in server.requests] == ["/v1/labels", "/v1/labels?file=a.txt"]
    server.answer = (422, {"code": "bad_labels", "message": "Not UTF-8."})
    with pytest.raises(RuntimeFailed, match="Not UTF-8"):
        client.labels("a.txt")
    server.answer = (200, {"names": []})
    with pytest.raises(RuntimeFailed, match="unexpected"):
        client.labels("a.txt")


def test_the_list_may_have_unknown_fields(server: Server) -> None:
    run = {"pipeline_id": 1, "run_id": 7, "state": "ERROR", "last_error": "gone", "new": 1}
    server.answer = (200, {"runtime_instance": "x", "pipelines": [run]})
    (status,) = HttpRuntimeClient(server.url).pipelines()
    assert (status.run_id, status.state, status.last_error) == (7, "ERROR", "gone")


@pytest.mark.parametrize("answer", [b"<html>", {"pipelines": [{"state": "BUSY"}]}, []])
def test_an_unexpected_list_is_an_error(server: Server, answer: Any) -> None:
    server.answer = (200, answer)
    with pytest.raises(RuntimeFailed):
        HttpRuntimeClient(server.url).pipelines()


@pytest.mark.parametrize(
    ("status", "body", "message", "known_run"),
    [
        (409, {"code": "port_in_use", "message": "Port 8601 is busy."}, "Port 8601 is busy.", 0),
        (409, {"message": "Old run.", "details": {"run_id": 9}}, "Old run.", 9),
        (422, {"detail": "S3cretX"}, "The video runtime answered with status 422.", 0),
        (500, b"S3cretX", "The video runtime answered with status 500.", 0),
        (500, [], "The video runtime answered with status 500.", 0),
    ],
)
def test_refusals(server: Server, status: int, body: Any, message: str, known_run: int) -> None:
    server.answer = (status, body)
    with pytest.raises(RuntimeFailed) as error:
        HttpRuntimeClient(server.url).start(SPEC)
    assert (str(error.value), error.value.known_run) == (message, known_run)


def test_unavailable(server: Server) -> None:
    server.answer = (503, {"code": "shutting_down", "message": "Shutting down."})
    with pytest.raises(RuntimeUnavailable, match="Shutting down"):
        HttpRuntimeClient(server.url).start(SPEC)
    with pytest.raises(RuntimeUnavailable, match="cannot be reached"):
        HttpRuntimeClient("http://runtime.invalid:8080").stop(1, 7)
