"""Reads one camera and hands its compressed frames to the main graph."""

import threading
import time
from typing import Any, Protocol

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from nightglass_runtime.deepstream.stats import MIN_STEP, OFFLINE_AFTER, CameraStats

RETRY_EVERY = 2.0
# Compressed frames waiting for the decoder. Above it, skip to a later key frame, so that the
# picture stays current.
MAX_WAITING = 12


class Graph(Protocol):
    def add_decoder(self, index: int, codec: str) -> Any: ...

    def running_time(self) -> int: ...


class CameraReader(threading.Thread):
    """Has a small pipeline of its own, and only that one is rebuilt after a loss.

    The decoder and the batcher never see the interruption: rebuilding them while frames are in
    flight made the whole graph hang.
    """

    def __init__(self, graph: Graph, index: int, url: str, stats: CameraStats) -> None:
        super().__init__(daemon=True, name=f"camera-{index}")
        self.reason: str | None = None  # why the camera is offline, safe to show
        self._graph, self._index, self._url, self._stats = graph, index, url, stats
        self._appsrc: Any = None
        self._last_packet = 0.0
        self._offset: int | None = None  # from the camera's time to the graph's
        self._sent = 0  # timestamp of the last frame handed over
        self._skipping = True
        self._started = False

    def run(self) -> None:
        while True:
            self._session()
            time.sleep(RETRY_EVERY)

    def _session(self) -> None:
        pipe = Gst.Pipeline.new(None)
        source = Gst.ElementFactory.make("rtspsrc", None)
        source.set_property("location", self._url)
        Gst.util_set_object_arg(source, "protocols", "tcp")
        source.set_property("latency", 100)
        source.set_property("drop-on-latency", True)
        source.connect("pad-added", self._on_pad, pipe)
        pipe.add(source)
        self._offset, self._skipping = None, True
        self._last_packet = time.monotonic()
        pipe.set_state(Gst.State.PLAYING)
        bus = pipe.get_bus()
        while time.monotonic() - self._last_packet < OFFLINE_AFTER:
            message = bus.timed_pop_filtered(
                500 * Gst.MSECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS
            )
            if message:
                self.reason = self._explain(message)
                break
        else:
            self.reason = "no video received"
        pipe.set_state(Gst.State.NULL)

    @staticmethod
    def _explain(message: Any) -> str:
        if message.type == Gst.MessageType.EOS:
            return "the camera ended the stream"
        error, debug = message.parse_error()
        domain = Gst.ResourceError.quark()
        if error.matches(domain, Gst.ResourceError.NOT_AUTHORIZED) or "(401)" in (debug or ""):
            return "wrong user name or password"
        if error.matches(domain, Gst.ResourceError.NOT_FOUND):
            return "stream not found"
        return "cannot connect"

    def _on_pad(self, _source: Any, pad: Any, pipe: Any) -> None:
        caps = (pad.get_current_caps() or pad.query_caps(None)).get_structure(0)
        codec = (caps.get_string("encoding-name") or "").lower()
        if caps.get_string("media") != "video" or codec not in ("h264", "h265"):
            return
        chain = Gst.parse_bin_from_description(
            f"rtp{codec}depay ! {codec}parse config-interval=-1 "
            f"! video/x-{codec},stream-format=byte-stream,alignment=au "
            "! appsink name=out emit-signals=true sync=false max-buffers=100",
            True,
        )
        chain.get_by_name("out").connect("new-sample", self._on_sample, codec)
        pipe.add(chain)
        chain.sync_state_with_parent()
        pad.link(chain.get_static_pad("sink"))

    def _on_sample(self, sink: Any, codec: str) -> Any:
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.EOS
        buffer = sample.get_buffer()
        self._last_packet = time.monotonic()
        if self._appsrc is None:
            self._appsrc = self._graph.add_decoder(self._index, codec)
        waiting = self._appsrc.get_property("current-level-buffers")
        if waiting > MAX_WAITING:
            self._skipping = True
        elif not buffer.has_flags(Gst.BufferFlags.DELTA_UNIT) and waiting < 3:
            self._skipping = False
        if self._skipping:
            if self._started:  # before the first key frame nothing could be shown anyway
                self._stats.dropped += 1
            return Gst.FlowReturn.OK
        self._started = True
        out = buffer.copy()
        pts = buffer.pts if buffer.pts != Gst.CLOCK_TIME_NONE else 0
        # A frame cannot be from the future: the batcher would hold it back until its time comes.
        offset = self._graph.running_time() - pts
        self._offset = offset if self._offset is None else min(self._offset, offset)
        self._sent = max(self._sent + MIN_STEP, pts + self._offset)
        self._stats.sent(self._sent)
        out.pts, out.dts = self._sent, Gst.CLOCK_TIME_NONE
        self._appsrc.set_property("caps", sample.get_caps())
        self._appsrc.emit("push-buffer", out)
        return Gst.FlowReturn.OK
