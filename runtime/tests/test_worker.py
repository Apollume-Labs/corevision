"""The worker's own logic, with real GStreamer but without DeepStream: the graph is a funnel."""

import io
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from corevision_runtime.contract import Start
from tests.conftest import request
from tests.gst import GLib, Gst, until

from corevision_runtime.deepstream import batch  # isort: skip
from corevision_runtime.deepstream import worker as module  # isort: skip
from corevision_runtime.deepstream.decoders import Decoders  # isort: skip


class FakeLibrary:
    """native/cv_ds.cpp, for a batch that holds these frames."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] | None = None

    def cv_batch(self, *_args: Any) -> bytes | None:
        return None if self.frames is None else json.dumps(self.frames).encode()


class FakeInfer:
    """nvinferserver, as far as its batch size goes. 0 is what it has when nobody sets one."""

    def __init__(self) -> None:
        self.size = 0

    def set_property(self, name: str, value: int) -> None:
        assert name == "batch-size"
        self.size = value

    def get_property(self, name: str) -> int:
        assert name == "batch-size"
        return self.size


class FakeWorker(module.Worker):
    limit: int | None = 8  # of the model; None: Triton does not answer

    def _limit(self) -> int:
        if self.limit is None:
            raise batch.NoAnswer("Connection refused")
        return self.limit

    def _build(self, config_path: str) -> None:
        self._pipe = Gst.Pipeline.new(None)
        self._mux = Gst.ElementFactory.make("funnel", "mux")
        sink = Gst.ElementFactory.make("fakesink", "infer")
        sink.set_property("async", False)
        self._pipe.add(self._mux)
        self._pipe.add(sink)
        self._mux.link(sink)
        self._infer = FakeInfer()
        self.fail_after = -1
        self._decoders = Decoders(self._pipe, self._mux, self.make)

    def make(self, name: str) -> Any:
        decoder = Gst.ElementFactory.make("identity", name)
        decoder.set_property("error-after", self.fail_after)
        return decoder

    @property
    def reports(self) -> list[dict[str, Any]]:
        assert isinstance(self._out, io.StringIO)
        return [json.loads(line) for line in self._out.getvalue().splitlines()]

    @property
    def errors(self) -> list[str]:
        return [report["error"] for report in self.reports if report["type"] == "error"]

    def handle_messages(self) -> None:
        while message := self._pipe.get_bus().pop():
            self._on_message(None, message)


@pytest.fixture
def make(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., FakeWorker]]:
    monkeypatch.setattr(module, "load_library", FakeLibrary)
    made = []

    def make(cameras: int = 1, batch_size: int | None = 1, limit: int | None = 8) -> FakeWorker:
        addresses = [{"id": i + 3, "rtsp_url": "rtsp://192.0.2.1/s"} for i in range(cameras)]
        body = request(cameras=addresses)
        body["settings"]["batch_size"] = batch_size
        start = Start.model_validate(body)
        made.append(FakeWorker(start, "", "triton:8001", io.StringIO(), b""))
        made[-1].limit = limit
        return made[-1]

    yield make
    for worker in made:
        worker._pipe.set_state(Gst.State.NULL)


def _gerror() -> Any:
    return GLib.Error.new_literal(Gst.stream_error_quark(), "broken", 1)


def push(source: Any, count: int = 5) -> None:
    for _ in range(count):
        source.emit("push-buffer", Gst.Buffer.new_wrapped(b"frame"))


def test_the_only_camera_can_lose_its_decoder(make: Callable[..., FakeWorker]) -> None:
    worker = make()
    worker._pipe.set_state(Gst.State.PLAYING)
    worker.fail_after = 2
    push(worker.add_decoder(0, "h264"))

    def failed() -> bool:
        worker.handle_messages()
        return worker._readers[0]._new_decoder

    assert until(failed)
    time.sleep(0.3)
    worker.handle_messages()
    assert worker.errors == []


def test_errors_of_a_replaced_decoder_are_ignored(make: Callable[..., FakeWorker]) -> None:
    worker = make(2)
    worker._pipe.set_state(Gst.State.PLAYING)
    worker.add_decoder(0, "h264")
    old = worker._decoders._branches[0][1]
    error = Gst.Message.new_error(old, _gerror(), "")
    worker.remove_decoder(0)
    worker.add_decoder(0, "h264")
    worker._on_message(None, error)
    assert not worker._readers[0]._new_decoder
    current = worker._decoders._branches[0][1]
    worker._on_message(None, Gst.Message.new_error(current, _gerror(), ""))
    assert [reader._new_decoder for reader in worker._readers] == [True, False]
    assert worker.errors == []


def test_an_error_of_inference_ends_the_pipeline(make: Callable[..., FakeWorker]) -> None:
    worker = make()
    infer = worker._pipe.get_by_name("infer")
    worker._on_message(None, Gst.Message.new_error(infer, _gerror(), ""))
    assert worker.errors == ["Triton could not run the model 'yolox_s' (broken)."]
    assert worker._code == 1


TOO_LARGE = (
    "The batch size 12 is too large: the model 'yolox_s' takes at most 8. Set the batch size to at "
    "most 8, or leave it empty. Then start the pipeline again."
)


@pytest.mark.parametrize(
    ("cameras", "batch_size", "expected", "how"),
    [
        (4, None, 4, "chosen automatically"),
        (9, None, 8, "chosen automatically"),
        (9, 3, 3, "set in the pipeline"),
    ],
)
def test_nvinferserver_gets_the_batch_size(
    make: Callable[..., FakeWorker],
    capfd: pytest.CaptureFixture[str],
    cameras: int,
    batch_size: int | None,
    expected: int,
    how: str,
) -> None:
    worker = make(cameras, batch_size)
    sizes: list[int] = []
    worker._set_playing = lambda: sizes.append(worker._infer.size)  # type: ignore[method-assign]
    assert worker._play() is True
    assert sizes == [expected]  # it cannot be changed once the graph plays
    assert f"batch size {expected}, {how}" in capfd.readouterr().err.splitlines()


def test_triton_answers_while_the_graph_waits(
    make: Callable[..., FakeWorker], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch, "PAUSE", 0.1)
    worker = make(9, None, None)
    timer = threading.Timer(1.5, setattr, (worker, "limit", 8))
    timer.start()
    assert worker._play() is True
    timer.join()
    assert worker._infer.size == 8
    # The supervisor must not take the worker for dead meanwhile.
    assert [report["type"] for report in worker.reports] == ["stats"]


def test_triton_stays_away(
    make: Callable[..., FakeWorker], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The text is that of a graph that does not start, and it comes in time."""
    monkeypatch.setattr(module, "PLAYING_TIMEOUT", 1.0)
    worker, go_on = make(9, None, None), threading.Event()
    monkeypatch.setattr(batch, "PAUSE", 0.1)
    monkeypatch.setattr(batch, "WAIT", 0.5)
    monkeypatch.setattr(worker, "_set_playing", go_on.wait)
    assert worker._play() is False
    go_on.set()
    assert worker._infer.size == 1
    assert worker.errors == ["Triton could not run the model 'yolox_s' (not ready within 1 s)."]


def test_the_waiting_leaves_time_for_the_graph() -> None:
    assert batch.WAIT + batch.TIMEOUT < module.PLAYING_TIMEOUT - 5


def test_a_stop_while_triton_is_asked(make: Callable[..., FakeWorker]) -> None:
    worker = make(9, None, None)
    timer = threading.Timer(0.3, worker._ended.set)
    timer.start()
    began = time.monotonic()
    assert worker._play() is False
    timer.join()
    assert time.monotonic() - began < 5
    assert (worker.errors, worker._code) == ([], 0)


def test_a_batch_size_above_the_limit_of_the_model(make: Callable[..., FakeWorker]) -> None:
    worker = make(9, 12)
    assert worker._play() is False
    assert (worker.errors, worker._code) == ([TOO_LARGE], 1)


def test_triton_refuses_the_batch_size_later(make: Callable[..., FakeWorker]) -> None:
    """It did not answer the first question, or has loaded the model again with another limit."""
    worker = make(9, 12, None)
    assert worker._play() is True
    worker.limit = 8
    infer = worker._pipe.get_by_name("infer")
    worker._on_message(None, Gst.Message.new_error(infer, _gerror(), ""))
    assert worker.errors == [TOO_LARGE]


def test_the_end_of_the_whole_graph_is_reported(make: Callable[..., FakeWorker]) -> None:
    worker = make()
    worker._on_message(None, Gst.Message.new_eos(worker._pipe))
    assert (worker.errors, worker._code) == (["The video stream ended."], 1)


def test_triton_stops_answering_while_running(make: Callable[..., FakeWorker]) -> None:
    worker, now = make(), time.monotonic()
    worker._running = True
    worker._timer.enter(1, now - 30)
    worker._timer.leave(1, now - 30, inferred=True)
    worker._timer.enter(2, now - 10)
    worker._every_second()
    assert worker.errors == []
    worker._timer.leave(2, now - 10, inferred=True)
    worker._timer.enter(3, now - 16)
    worker._every_second()
    assert worker.errors == ["Triton stopped answering for the model 'yolox_s'."]


@pytest.fixture
def close_stdin(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], None]]:
    """Gives run() a stdin of its own, and closes it when called."""
    ours, theirs = os.pipe()
    read, closed = os.read, threading.Event()
    monkeypatch.setattr(os, "read", lambda fd, size: read(fd or ours, size))
    monkeypatch.setattr(GLib, "unix_signal_add", lambda *_args: 0, raising=False)

    def close() -> None:
        if not closed.is_set():
            closed.set()
            os.close(theirs)

    # So that a failing test ends too.
    timer = threading.Timer(10, close)
    timer.start()
    yield close
    timer.cancel()
    close()


def test_run_reads_the_cameras_until_stdin_is_closed(
    make: Callable[..., FakeWorker],
    monkeypatch: pytest.MonkeyPatch,
    close_stdin: Callable[[], None],
) -> None:
    worker, started = make(), threading.Event()

    def start() -> None:
        started.set()
        close_stdin()

    monkeypatch.setattr(worker._readers[0], "start", start)
    assert worker.run() == 0
    assert started.is_set()
    assert worker.errors == []


def test_stdin_is_closed_while_the_graph_starts(
    make: Callable[..., FakeWorker],
    monkeypatch: pytest.MonkeyPatch,
    close_stdin: Callable[[], None],
) -> None:
    monkeypatch.setattr(module, "PLAYING_TIMEOUT", 3.0)
    worker, go_on = make(), threading.Event()
    monkeypatch.setattr(worker, "_set_playing", go_on.wait)
    threading.Timer(0.3, close_stdin).start()
    assert worker.run() == 0
    go_on.set()
    assert worker.errors == []


def test_the_time_for_the_first_video(
    make: Callable[..., FakeWorker], monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = make()
    now = time.monotonic()
    # Building the graph took long: that is not the cameras' fault.
    monkeypatch.setattr(time, "monotonic", lambda: now + 100)
    for reader in worker._readers:
        monkeypatch.setattr(reader, "start", lambda: None)
    worker._start_readers()
    monkeypatch.setattr(time, "monotonic", lambda: now + 124)
    worker._every_second()
    assert worker.errors == []
    monkeypatch.setattr(time, "monotonic", lambda: now + 126)
    worker._every_second()
    assert worker.errors == ["No video within 25 s (camera 3: no video received)."]


def test_frames_are_counted_and_reported(make: Callable[..., FakeWorker]) -> None:
    worker = make(2)
    worker._on_result(Gst.Buffer.new())
    assert worker.reports == []
    box = {"xyxy": [1, 2, 3, 4], "score": 0.9, "class": "bus", "track_id": None}
    size = {"frame_width": 1280, "frame_height": 720, "inferred": True}
    # More than a megabyte, as with a very low threshold.
    library: Any = worker._library
    library.frames = [{"source": 1, "pts": 5, "frame_id": 1, "detections": [box] * 20_000} | size]
    for _ in range(2):
        worker._on_result(Gst.Buffer.new())
    assert [report["type"] for report in worker.reports] == ["started", "events", "events"]
    event = worker.reports[1]["events"][0]
    assert (event["camera_id"], len(event["detections"])) == (4, 20_000)
    assert [stats.done for stats in worker._stats] == [0, 2]


def test_a_graph_that_does_not_start_names_the_model(
    make: Callable[..., FakeWorker], monkeypatch: pytest.MonkeyPatch
) -> None:
    """nvinferserver waits for Triton in there."""
    monkeypatch.setattr(module, "PLAYING_TIMEOUT", 2.0)
    worker, go_on = make(), threading.Event()
    monkeypatch.setattr(worker, "_set_playing", go_on.wait)
    assert worker._play() is False
    go_on.set()
    assert worker.errors == ["Triton could not run the model 'yolox_s' (not ready within 2 s)."]
    # The supervisor must not take the worker for dead meanwhile.
    assert [report["type"] for report in worker.reports][:1] == ["stats"]


def test_a_stop_while_the_graph_starts(
    make: Callable[..., FakeWorker], monkeypatch: pytest.MonkeyPatch
) -> None:
    worker, go_on = make(), threading.Event()
    monkeypatch.setattr(worker, "_set_playing", go_on.wait)
    threading.Timer(0.3, worker._ended.set).start()
    began = time.monotonic()
    assert worker._play() is False
    assert time.monotonic() - began < 5
    go_on.set()
    assert (worker.errors, worker._code) == ([], 0)


def test_a_graph_that_starts(make: Callable[..., FakeWorker]) -> None:
    worker = make()
    assert worker._play() is True
    assert worker._pipe.get_state(Gst.SECOND)[1] == Gst.State.PLAYING


@pytest.mark.parametrize("error", ["RuntimeError", "ValueError"])
def test_python_never_shuts_down_in_the_worker(error: str) -> None:
    """GStreamer can crash in there, as long as threads of it still work."""
    program = f"""
import atexit, json, tests.gst
from corevision_runtime.deepstream import worker
from tests.conftest import request
atexit.register(print, "Python shuts down", flush=True)
def fail(*_args): raise {error}("broken")
worker.Worker = fail
worker.main()
"""
    result = subprocess.run(
        [sys.executable, "-c", program, "config", "triton:8001"],
        input=json.dumps(request()) + "\n",
        capture_output=True,
        text=True,
        cwd=os.path.dirname(os.path.dirname(__file__)),
        timeout=60,
    )
    assert result.returncode == 1
    assert "broken" in result.stdout + result.stderr
    assert "Python shuts down" not in result.stdout + result.stderr
