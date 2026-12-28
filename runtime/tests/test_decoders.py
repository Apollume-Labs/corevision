"""Replacing the decoder of one camera while the others go on, with real GStreamer.

The decoder here runs on the CPU, and a funnel stands in for the batcher.
"""

import threading
import time
from collections import Counter
from collections.abc import Iterator
from typing import Any

import pytest

from tests.gst import Gst, until

from corevision_runtime.deepstream import decoders  # isort: skip
from corevision_runtime.deepstream.decoders import Decoders  # isort: skip


class Graph:
    def __init__(self) -> None:
        self.pipe = Gst.Pipeline.new(None)
        self.mux = Gst.ElementFactory.make("funnel", None)
        sink = Gst.ElementFactory.make("fakesink", None)
        sink.set_property("async", False)
        sink.set_property("sync", False)
        self.pipe.add(self.mux)
        self.pipe.add(sink)
        self.mux.link(sink)
        self.fail_after = -1
        self.end_seen = False
        self.hang: threading.Event | None = None
        self.hanging = False
        self.pictures: Counter[int] = Counter()
        self.decoders = Decoders(self.pipe, self.mux, self.make_decoder)
        self.pipe.set_state(Gst.State.PLAYING)

    def make_decoder(self, name: str) -> Any:
        decoder = Gst.ElementFactory.make("identity", name)
        decoder.set_property("error-after", self.fail_after)
        index = self.decoders.camera_of(name)
        assert index is not None

        hang = self.hang

        def count(*_args: Any) -> Any:
            if hang:
                self.hanging = True
                hang.wait()
            self.pictures[index] += 1
            return Gst.PadProbeReturn.OK

        decoder.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, count)
        return decoder

    def ended(self) -> bool:
        """Whether the whole graph has come to its end."""
        time.sleep(0.3)
        self.errors()
        return self.end_seen

    def errors(self) -> list[str]:
        found = []
        while message := self.pipe.get_bus().pop():
            if message.type == Gst.MessageType.ERROR:
                found.append(message.src.get_name())
            self.end_seen |= message.type == Gst.MessageType.EOS
        return found


@pytest.fixture
def graph() -> Iterator[Graph]:
    graph = Graph()
    yield graph
    graph.pipe.set_state(Gst.State.NULL)


def push(source: Any, count: int = 5) -> None:
    for _ in range(count):
        source.emit("push-buffer", Gst.Buffer.new_wrapped(b"frame"))


def test_one_failing_decoder_is_replaced_and_the_others_go_on(graph: Graph) -> None:
    good = graph.decoders.add(1, "h264")
    graph.fail_after = 2
    bad = graph.decoders.add(0, "h264")
    push(good)
    push(bad)
    errors: list[str] = []

    def failed() -> bool:
        errors.extend(graph.errors())
        return bool(errors)

    assert until(failed)
    assert {graph.decoders.camera_of(name) for name in errors} == {0}
    assert all(graph.decoders.is_current(name) for name in errors)

    graph.decoders.remove(0)
    assert not any(graph.decoders.is_current(name) for name in errors)
    graph.fail_after = -1
    graph.pictures.clear()
    push(graph.decoders.add(0, "h265"))
    push(good)
    assert until(lambda: graph.pictures[0] == 5 and graph.pictures[1] == 5)
    # The replaced one can still have reported another error before it ended.
    assert set(graph.errors()) <= {"in0_1", "dec0_1"}


def test_the_only_decoder_can_fail_without_ending_the_graph(graph: Graph) -> None:
    graph.fail_after = 2
    push(graph.decoders.add(0, "h264"))
    assert until(lambda: graph.errors())
    assert not graph.ended()
    graph.decoders.remove(0)
    graph.fail_after = -1
    graph.pictures.clear()
    push(graph.decoders.add(0, "h264"))
    assert until(lambda: graph.pictures[0] == 5)
    assert not graph.ended()


def test_a_decoder_that_never_ends_is_left_behind(
    graph: Graph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decoders, "REMOVE_WITHIN", 0.5, raising=False)
    good = graph.decoders.add(1, "h264")
    graph.hang = hang = threading.Event()
    push(graph.decoders.add(0, "h264"))
    timer = threading.Timer(8, hang.set)  # so that a failing test ends
    timer.start()
    assert until(lambda: graph.hanging)
    assert graph.decoders.remove(0) is False
    assert not hang.is_set()
    timer.cancel()
    graph.hang = None
    push(graph.decoders.add(0, "h264"))
    push(good)
    assert until(lambda: graph.pictures[0] == 5 and graph.pictures[1] == 5)
    assert graph.decoders.remove(0) is True
    hang.set()
    # The old one tidies up after itself when it does end.
    assert until(lambda: graph.pipe.numchildren == 5)


def test_many_replacements_leave_nothing_behind(graph: Graph) -> None:
    for _ in range(20):
        push(graph.decoders.add(0, "h264"))
        graph.decoders.remove(0)
    assert graph.pipe.numchildren == 2  # the funnel and the sink
    assert graph.mux.numsinkpads == 1


def test_elements_of_all_cameras_are_not_one_cameras(graph: Graph) -> None:
    for name in ("infer", "mux", "encoder", "in", "in1", "dec1_x"):
        assert graph.decoders.camera_of(name) is None
