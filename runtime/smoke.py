"""Checks the real chain: cameras, decoding, Triton, tracking, preview and reports. Needs a GPU.

    docker compose --profile gpu --profile demo up --build -d
    docker compose exec runtime python3 smoke.py [MODEL [WIDTHxHEIGHT]]

MODEL is a YOLOX model in Triton with the COCO classes, yolox_s if not given. The size is
that of the preview, 1280x720 if not given.

It starts a second supervisor inside the container, with ports of its own, so the backend and its
pipelines are not involved. Ports 8619 and 8620 must be free. Ends with code 0 when all is well.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PASSWORD = "Sm0keSecret"
CAMERA = f"rtsp://smoke:{PASSWORD}@demo-camera:8554/"
API_PORT, REPORT_PORT = 18080, 18081
MODEL = sys.argv[1] if len(sys.argv) > 1 else "yolox_s"
SIZE = sys.argv[2] if len(sys.argv) > 2 else "1280x720"
WIDTH, HEIGHT = (int(number) for number in SIZE.split("x"))
API = f"http://127.0.0.1:{API_PORT}"
messages: list[dict[str, Any]] = []


class Reports(BaseHTTPRequestHandler):
    """Stands in for the backend."""

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages.extend(body["messages"])
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        pass


def call(path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(API + path, data, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def start(pipeline_id: int, run_id: int, port: int, cameras: list[str], model: str) -> None:
    code, answer = call(
        "/v1/pipelines",
        {
            "pipeline_id": pipeline_id,
            "run_id": run_id,
            "model": {"triton_model_name": model, "triton_model_version": "1"},
            "cameras": [{"id": i + 1, "rtsp_url": CAMERA + c} for i, c in enumerate(cameras)],
            "settings": {
                "batch_size": None,
                "infer_interval": 0,
                "threshold": 0.5,
                "tracker_enabled": True,
                "output_rtsp_port": port,
                "width": WIDTH,
                "height": HEIGHT,
            },
        },
    )
    check(code == 202, f"pipeline {pipeline_id} run {run_id} is accepted", answer)


def status(pipeline_id: int) -> dict[str, Any]:
    pipelines = call("/v1/pipelines")[1]["pipelines"]
    found: dict[str, Any] = next(p for p in pipelines if p["pipeline_id"] == pipeline_id)
    return found


def check(good: bool, what: str, seen: object = "") -> None:
    print(("ok    " if good else "FAILED") + " " + what, flush=True)
    if not good:
        raise SystemExit(f"seen: {seen}")


def wait(what: str, condition: Callable[[], Any], seconds: float, seen: Callable[[], Any]) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            check(False, what, seen())
        time.sleep(0.2)
    check(True, what)


def wait_for(pipeline_id: int, state: str, seconds: float) -> None:
    wait(
        f"pipeline {pipeline_id} is {state} within {seconds:.0f} s",
        lambda: status(pipeline_id)["state"] == state,
        seconds,
        lambda: status(pipeline_id),
    )


def workers(*pipeline_ids: int) -> list[int]:
    markers = [f"deepstream.worker\0/tmp/pipeline-{i}-" for i in pipeline_ids or (901, 902)]
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            command = (folder / "cmdline").read_text()
            if any(marker in command for marker in markers):
                found.append(int(folder.name))
        except OSError:  # it has just ended
            continue
    return found


def preview_works(port: int) -> bool:
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    Gst.init(None)
    pipe = Gst.parse_launch(
        f"rtspsrc location=rtsp://127.0.0.1:{port}/live protocols=tcp ! rtph264depay ! h264parse "
        f"! video/x-h264,width={WIDTH},height={HEIGHT} ! fakesink num-buffers=50"
    )
    pipe.set_state(Gst.State.PLAYING)
    ending = Gst.MessageType.EOS | Gst.MessageType.ERROR
    message = pipe.get_bus().timed_pop_filtered(15 * Gst.SECOND, ending)
    pipe.set_state(Gst.State.NULL)
    return message is not None and message.type == Gst.MessageType.EOS


def boxes(pipeline_id: int, camera_id: int) -> list[dict[str, Any]]:
    return [
        box | {"frame": (m["event"]["frame_width"], m["event"]["frame_height"])}
        for m in list(messages)
        if m["type"] == "detections"
        and (m["event"]["pipeline_id"], m["event"]["camera_id"]) == (pipeline_id, camera_id)
        for box in m["event"]["detections"]
    ]


def has_tracked_box(pipeline_id: int, camera_id: int) -> bool:
    return any(b["class"] and b["track_id"] for b in boxes(pipeline_id, camera_id))


def online(pipeline_id: int) -> list[bool]:
    return [c["online"] and c["fps"] > 0 for c in status(pipeline_id)["cameras"]]


def scenario(supervisor: subprocess.Popen[bytes], log: Path, model: str) -> None:
    wait("the supervisor answers", healthy, 30, log.read_text)

    start(901, 1, 8619, ["cam-1", "cam-2"], model)
    wait_for(901, "RUNNING", 60)  # a first start loads all plugins
    # The worker reads it back from nvinferserver, and writes it before the graph starts.
    check(
        "batch size 2, chosen automatically" in log.read_text(),
        "nvinferserver has the batch size for two cameras",
        [line for line in log.read_text().splitlines() if "batch" in line],
    )
    wait("both cameras are online", lambda: online(901) == [True, True], 15, lambda: status(901))
    for camera_id in (1, 2):
        wait(
            f"camera {camera_id} has detections with a class and a track",
            partial(has_tracked_box, 901, camera_id),
            30,
            lambda: messages[-3:],
        )
    inside = [
        0 <= b["xyxy"][0] < b["xyxy"][2] <= b["frame"][0]
        and 0 <= b["xyxy"][1] < b["xyxy"][3] <= b["frame"][1]
        for b in boxes(901, 1)
    ]
    check(all(inside), "all boxes are inside the camera's frame", inside.count(False))
    check(preview_works(8619), "the preview can be read over RTSP, in the right size")
    code, answer = call("/v1/pipelines/901/display", {"run_id": 1, "min_score": 0.9})
    check(
        (code, answer["display_min_score"]) == (200, 0.9), "the drawn boxes can be limited", answer
    )
    messages.clear()
    wait(
        "events still have boxes below that score",
        lambda: any(b["score"] < 0.9 for b in boxes(901, 1)),
        15,
        lambda: status(901),
    )

    start(902, 1, 8620, ["cam-3", "missing"], model)
    wait_for(902, "RUNNING", 60)
    wait(
        "a missing camera is offline with a reason",
        lambda: status(902)["cameras"][1]["reason"],
        15,
        lambda: status(902),
    )
    [victim] = workers(902)
    os.kill(victim, signal.SIGKILL)
    wait_for(902, "ERROR", 10)
    check(status(901)["state"] == "RUNNING", "the other pipeline goes on")

    start(902, 2, 8620, ["cam-3"], "not_a_model")
    wait_for(902, "ERROR", 40)
    error = status(902)["last_error"]
    check("not_a_model" in error, "an unknown model is named in the error", error)

    start(901, 2, 8619, ["cam-1"], model)
    check(status(901)["run_id"] == 2, "a newer run replaces the active one on the same port")
    wait_for(901, "RUNNING", 40)
    began = time.monotonic()
    code, answer = call("/v1/pipelines/901/stop", {"run_id": 2})
    check((code, answer["state"]) == (200, "STOPPED"), "stop answers STOPPED", answer)
    check(time.monotonic() - began < 15, "within 15 s")
    check(workers() == [], "no worker is left", workers())

    start(901, 3, 8619, ["cam-1"], model)
    wait_for(901, "RUNNING", 40)
    supervisor.kill()
    wait("workers end when the supervisor is gone", lambda: workers() == [], 10, workers)
    check(PASSWORD not in log.read_text(), "the log holds no camera password")
    check(PASSWORD not in json.dumps(messages), "the reports hold no camera password")


def healthy() -> bool:
    try:
        return call("/health")[0] == 200
    except OSError:
        return False


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", REPORT_PORT), Reports)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    command = [sys.executable, "-m", "uvicorn", "--factory"]
    command += ["nightglass_runtime.api:create_deepstream_app", "--port", str(API_PORT)]
    environment = os.environ | {"NG_REPORT_URL": f"http://127.0.0.1:{REPORT_PORT}/"}
    with tempfile.TemporaryDirectory() as folder:
        log = Path(folder) / "supervisor.log"
        with log.open("wb") as output:
            supervisor = subprocess.Popen(
                command, env=environment, stdout=output, stderr=subprocess.STDOUT
            )
        try:
            scenario(supervisor, log, MODEL)
        except SystemExit:
            print(log.read_text()[-5000:].replace(PASSWORD, "***"))
            raise
        finally:
            supervisor.terminate()
            supervisor.wait(20)
    print("All checks passed.")


if __name__ == "__main__":
    main()
