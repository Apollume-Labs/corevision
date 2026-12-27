"""The worker's own logic, with real GStreamer but without DeepStream: the graph is a funnel."""

import io
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from nightglass_runtime.contract import Start
from tests.conftest import request
from tests.gst import GLib, Gst, until

from nightglass_runtime.deepstream import worker as module  # isort: skip
from nightglass_runtime.deepstream.decoders import Decoders  # isort: skip


class FakeLibrary:
    """native/ng_ds.cpp, for a batch that holds these frames."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] | None = None

    def ng_batch(self, *_args: Any) -> bytes | None:
        return None if self.frames is None else json.dumps(self.frames).encode()


class FakeWorker(module.Worker):
    def _build(self, config_path: str) -> None:
        self._pipe = Gst.Pipeline.new(None)
        self._mux = Gst.ElementFactory.make("funnel", "mux")
        sink = Gst.ElementFactory.make("fakesink", "infer")
        sink.set_property("async", False)
        self._pipe.add(self._mux)
        self._pipe.add(sink)
        self._mux.link(sink)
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

    def make(cameras: int = 1) -> FakeWorker:
        addresses = [{"id": i + 3, "rtsp_url": "rtsp://192.0.2.1/s"} for i in range(cameras)]
        start = Start.model_validate(request(cameras=addresses))
        made.append(FakeWorker(start, "", io.StringIO(), b""))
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
