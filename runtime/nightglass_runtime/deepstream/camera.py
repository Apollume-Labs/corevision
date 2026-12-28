"""Reads one camera and hands its compressed frames to a decoder in the main graph."""

import sys
import threading
import time
from typing import Any, Protocol
from urllib.parse import urlsplit

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstRtsp", "1.0")
from gi.repository import Gst, GstRtsp

from nightglass_runtime.deepstream.bitstream import has_parameter_sets, parameter_sets
from nightglass_runtime.deepstream.stats import MIN_STEP, OFFLINE_AFTER, CameraStats

RETRY_EVERY = 2.0
# Compressed frames waiting for the decoder. Above it, skip to a later key frame, so that the
# picture stays current.
MAX_WAITING = 12
RESUME_BELOW = 3
# A decoder that takes no frame for so long will never go on. Only late inference can hold it up:
# then all picture buffers are in use.
STUCK_AFTER = 5.0
# Decoders that did not end. More of them would fill the GPU memory, which all cameras share.
MAX_LEFT_BEHIND = 3
UNDECODABLE = "the video cannot be decoded"
NO_ANSWER = "the model does not answer"
SENT_ON = "the camera sends on to another address"
RTSPS_PORT = 322  # as in the connection check of the backend. GStreamer would take 554.


class Graph(Protocol):
    def add_decoder(self, index: int, codec: str) -> Any: ...

    def remove_decoder(self, index: int) -> bool:
        """False if it did not end and still holds its GPU memory."""

    def running_time(self) -> int: ...

    def inference_is_late(self) -> bool: ...


def with_port(url: str) -> str:
    """The address with the port that the backend has checked."""
    parts = urlsplit(url)
    if parts.scheme != "rtsps" or parts.port is not None:
        return url
    return parts._replace(netloc=f"{parts.netloc.rstrip(':')}:{RTSPS_PORT}").geturl()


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
        self._left_behind = 0
        self._codec: str | None = None
        self._appsrc: Any = None
        self._first_packet = 0.0  # of the current session
        self._last_packet = 0.0
        self._parameter_sets = b""
        self._offset: int | None = None  # from the camera's time to the graph's
        self._sent = 0  # timestamp of the last frame handed over
        self._full: tuple[int, float] | None = None  # frames waiting, and since when unchanged
        self._skipping = True
        self._seen_key_frame = False

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name=f"camera-{self._index}").start()

    @property
    def reason(self) -> str | None:
        """Why the camera is offline, safe to show. Only useful while it is."""
        now = time.monotonic()
        receiving = 0 < self._first_packet < now - OFFLINE_AFTER and now - self._last_packet < 1
        if receiving and not self._problem:
            # Video arrives, but no picture comes out.
            return NO_ANSWER if self._graph.inference_is_late() else UNDECODABLE
        return self._reason

    def decoder_failed(self) -> None:
        """Can be called from any thread."""
        self._new_decoder = True
        self._problem = UNDECODABLE

    def _run(self) -> None:
        while self._left_behind < MAX_LEFT_BEHIND:
            try:
                if not self._new_decoder:  # it can also fail in the pause after a session
                    self._session()
                if self._new_decoder:
                    self._replace_decoder()
            except Exception as e:  # this thread must live as long as the pipeline
                self._reason = "cannot connect"
                sys.stderr.write(f"camera {self._index}: {type(e).__name__}: {e}\n")
            time.sleep(RETRY_EVERY)
        self._reason = "the video decoder stopped, start the pipeline again"

    def _replace_decoder(self) -> None:
        if self._appsrc is not None:
            self._appsrc = None
            if not self._graph.remove_decoder(self._index):
                self._left_behind += 1
        self._codec = None
        self._new_decoder = False

    def _session(self) -> None:
        pipe = Gst.Pipeline.new(None)
        source = Gst.ElementFactory.make("rtspsrc", None)
        source.set_property("location", with_port(self._url))
        Gst.util_set_object_arg(source, "protocols", "tcp")
        # Cameras use self-signed certificates, so it proves nothing here (SECURITY.md).
        Gst.util_set_object_arg(source, "tls-validation-flags", "0")
        source.set_property("latency", 100)
        source.set_property("drop-on-latency", True)
        source.connect("before-send", self._on_request, source.get_property("location"))
        # Do not pass `pipe` along: it would hold itself through its own child, and never be freed.
        source.connect("pad-added", self._on_pad)
        pipe.add(source)
        self._offset, self._skipping, self._problem, self._full = None, True, None, None
        self._first_packet, self._last_packet = 0.0, time.monotonic()
        pipe.set_state(Gst.State.PLAYING)
        bus = pipe.get_bus()
        reason = "no video received"
        while time.monotonic() - self._last_packet < OFFLINE_AFTER:
            if self._problem or self._new_decoder:
                reason = UNDECODABLE
                break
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

    def _on_request(self, source: Any, request: Any, location: str) -> bool:
        """GStreamer follows a camera to any address. The backend has checked only this one.

        It starts again there, with OPTIONS or DESCRIBE. In later requests `location` can be what the
        camera calls itself in its description, such as its address behind NAT: that is no other
        connection. Requests that only keep the connection open do not come through here.
        """
        starts = GstRtsp.RTSPMethod.OPTIONS | GstRtsp.RTSPMethod.DESCRIBE
        if source.get_property("location") == location:
            return True
        if not request.parse_request().method & starts:
            return True
        self._problem = SENT_ON
        return False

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
        self._parameter_sets = parameter_sets(codec, caps.get_string)
        # Without h264parse: a damaged stream can crash it, and with it all cameras.
        chain = Gst.parse_bin_from_description(
            f"rtp{codec}depay ! video/x-{codec},stream-format=byte-stream,alignment=au "
            "! appsink name=out emit-signals=true sync=false max-buffers=100",
            True,
        )
        chain.get_by_name("out").connect("new-sample", self._on_sample, codec)
        source.get_parent().add(chain)
        chain.sync_state_with_parent()
        pad.link(chain.get_static_pad("sink"))

    def _is_stuck(self, waiting: int) -> bool:
        """While frames are skipped, nothing is added, so the number must go down."""
        if waiting < RESUME_BELOW or not self._skipping or self._graph.inference_is_late():
            self._full = None
        elif self._full is None or self._full[0] != waiting:
            self._full = waiting, time.monotonic()
        return self._full is not None and time.monotonic() - self._full[1] > STUCK_AFTER

    def _on_sample(self, sink: Any, codec: str) -> Any:
        sample = sink.emit("pull-sample")
        if sample is None or self._problem:
            return Gst.FlowReturn.EOS
        buffer = sample.get_buffer()
        self._last_packet = time.monotonic()
        self._first_packet = self._first_packet or self._last_packet
        key_frame = not buffer.has_flags(Gst.BufferFlags.DELTA_UNIT)
        if self._appsrc is None:
            self._appsrc = self._graph.add_decoder(self._index, codec)
        waiting = self._appsrc.get_property("current-level-buffers")
        if self._is_stuck(waiting):
            sys.stderr.write(f"camera {self._index}: the decoder hangs, making a new one\n")
            self.decoder_failed()
            return Gst.FlowReturn.EOS
        if waiting > MAX_WAITING:
            self._skipping = True
        elif key_frame and waiting < RESUME_BELOW:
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
        if key_frame and self._parameter_sets:
            data = buffer.extract_dup(0, buffer.get_size())
            if not has_parameter_sets(codec, data):
                out = Gst.Buffer.new_wrapped(self._parameter_sets + data)
        out.pts, out.dts = self._sent, Gst.CLOCK_TIME_NONE
        self._appsrc.set_property("caps", sample.get_caps())
        self._appsrc.emit("push-buffer", out)
        return Gst.FlowReturn.OK
