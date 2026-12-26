"""Reads one camera and hands its compressed frames to a decoder in the main graph."""

import sys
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
UNDECODABLE = "the video cannot be decoded"


class Graph(Protocol):
    def add_decoder(self, index: int, codec: str) -> Any: ...

    def remove_decoder(self, index: int) -> None: ...

    def running_time(self) -> int: ...


class CameraReader:
    """Has a small pipeline of its own, which is rebuilt after every loss.

    The decoder stays as it is during a normal loss. It is replaced only when it failed or when the
    camera comes back with another codec.
    """

    def __init__(self, graph: Graph, index: int, url: str, stats: CameraStats) -> None:
        self._graph, self._index, self._url, self._stats = graph, index, url, stats
        self._reason: str | None = None
        self._problem: str | None = None  # ends the current session
        self._new_decoder = False
        self._codec: str | None = None
        self._appsrc: Any = None
        self._last_packet = 0.0
        self._offset: int | None = None  # from the camera's time to the graph's
        self._sent = 0  # timestamp of the last frame handed over
        self._skipping = True
        self._seen_key_frame = False

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name=f"camera-{self._index}").start()

    @property
    def reason(self) -> str | None:
        """Why the camera is offline, safe to show. Only useful while it is."""
        receiving = time.monotonic() - self._last_packet < 1
        if receiving and self._appsrc is not None and not self._problem:
            return UNDECODABLE  # video arrives, but no picture comes out
        return self._reason

    def decoder_failed(self) -> None:
        """Can be called from any thread."""
        self._new_decoder = True
        self._problem = UNDECODABLE

    def _run(self) -> None:
        while True:
            try:
                self._session()
                if self._new_decoder:
                    self._replace_decoder()
            except Exception as e:  # this thread must live as long as the pipeline
                self._reason = "cannot connect"
                sys.stderr.write(f"camera {self._index}: {type(e).__name__}: {e}\n")
            time.sleep(RETRY_EVERY)

    def _replace_decoder(self) -> None:
        if self._appsrc is not None:
            self._appsrc = None
            self._graph.remove_decoder(self._index)
        self._codec = None
        self._new_decoder = False

    def _session(self) -> None:
        pipe = Gst.Pipeline.new(None)
        source = Gst.ElementFactory.make("rtspsrc", None)
        source.set_property("location", self._url)
        Gst.util_set_object_arg(source, "protocols", "tcp")
        source.set_property("latency", 100)
        source.set_property("drop-on-latency", True)
        # Do not pass `pipe` along: it would hold itself through its own child, and never be freed.
        source.connect("pad-added", self._on_pad)
        pipe.add(source)
        self._offset, self._skipping, self._problem = None, True, None
        self._last_packet = time.monotonic()
        pipe.set_state(Gst.State.PLAYING)
        bus = pipe.get_bus()
        reason = "no video received"
        while time.monotonic() - self._last_packet < OFFLINE_AFTER and not self._problem:
            message = bus.timed_pop_filtered(
                200 * Gst.MSECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS
            )
            if message:
                reason = self._explain(message)
                break
        self._reason = self._problem or reason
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

    def _on_pad(self, source: Any, pad: Any) -> None:
        caps = (pad.get_current_caps() or pad.query_caps(None)).get_structure(0)
        if caps.get_string("media") != "video":
            return
        codec = (caps.get_string("encoding-name") or "").lower()
        if codec not in ("h264", "h265"):
            self._problem = "unsupported video codec"
            return
        if self._codec not in (None, codec):
            self._new_decoder = True
            self._problem = "the camera changed its video codec"
            return
        self._codec = codec
        chain = Gst.parse_bin_from_description(
            f"rtp{codec}depay ! {codec}parse config-interval=-1 "
            f"! video/x-{codec},stream-format=byte-stream,alignment=au "
            "! appsink name=out emit-signals=true sync=false max-buffers=100",
            True,
        )
        chain.get_by_name("out").connect("new-sample", self._on_sample, codec)
        source.get_parent().add(chain)
        chain.sync_state_with_parent()
        pad.link(chain.get_static_pad("sink"))

    def _on_sample(self, sink: Any, codec: str) -> Any:
        sample = sink.emit("pull-sample")
        if sample is None or self._problem:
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
            if self._seen_key_frame:  # before the first one nothing could be shown anyway
                self._stats.skipped()
            return Gst.FlowReturn.OK
        self._seen_key_frame = True
        pts = buffer.pts if buffer.pts != Gst.CLOCK_TIME_NONE else 0
        # A frame cannot be from the future: the batcher would hold it back until its time comes.
        offset = self._graph.running_time() - pts
        self._offset = offset if self._offset is None else min(self._offset, offset)
        self._sent = max(self._sent + MIN_STEP, pts + self._offset)
        self._stats.sent(self._sent)
        # A plain copy() is read-only with the Python bindings of GStreamer 1.28.
        out = buffer.copy_deep()
        out.pts, out.dts = self._sent, Gst.CLOCK_TIME_NONE
        self._appsrc.set_property("caps", sample.get_caps())
        self._appsrc.emit("push-buffer", out)
        return Gst.FlowReturn.OK
