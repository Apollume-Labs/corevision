"""Runs one pipeline: python -m corevision_runtime.deepstream.worker CONFIG TRITON_HOST:PORT

How it talks to the supervisor is described in corevision_runtime/engine.py.
"""

import contextlib
import ctypes
import itertools
import json
import math
import os
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any, TextIO

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
gi.require_version("GstRtspServer", "1.0")
from gi.repository import GLib, Gst, GstRtspServer

from corevision_runtime.contract import Start
from corevision_runtime.deepstream import batch
from corevision_runtime.deepstream.camera import CameraReader
from corevision_runtime.deepstream.decoders import Decoders
from corevision_runtime.deepstream.stats import (
    CameraStats,
    InferenceTimer,
    bitrate,
    detection_events,
    grid,
)

DEEPSTREAM = "/opt/nvidia/deepstream/deepstream"
_CONFIGS = f"{DEEPSTREAM}/samples/configs/deepstream-app"
TRACKERS = {
    "nvdcf": f"{_CONFIGS}/config_tracker_NvDCF_perf.yml",
    "nvsort": f"{_CONFIGS}/config_tracker_NvSORT.yml",
    "iou": f"{_CONFIGS}/config_tracker_IOU.yml",
}
LIBRARY = "/app/libcv_ds.so"
FIRST_FRAME_TIMEOUT = 25  # seconds
PLAYING_TIMEOUT = 30.0
NOBODY = (-1, 0)  # is followed


def load_library() -> ctypes.CDLL:
    library = ctypes.CDLL(LIBRARY)
    library.cv_batch_inferred.argtypes = [ctypes.c_void_p]
    library.cv_batch.argtypes = [
        ctypes.c_void_p,
        ctypes.c_float,
        ctypes.c_float,
        ctypes.c_float,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
    ]
    library.cv_batch.restype = ctypes.c_char_p
    return library


class Worker:
    def __init__(
        self, start: Start, config_path: str, triton_url: str, out: TextIO, orders: bytes
    ) -> None:
        self._start, self._settings = start, start.settings
        self._triton_url = triton_url
        self._out, self._out_lock = out, threading.Lock()
        self._library = load_library()
        self._loop = GLib.MainLoop()
        self._code = 0
        self._running = False
        self._min_score = start.settings.threshold  # of the objects that are marked
        self._followed = NOBODY
        self._orders = orders  # what has already been read of them
        self._probe_failed = False
        self._ended = threading.Event()  # the supervisor wants it to end
        self._reading_since = math.inf
        self._timer = InferenceTimer()
        self._stats = [CameraStats(camera.id) for camera in start.cameras]
        self._build(config_path)
        self._readers = [
            CameraReader(self, i, camera.rtsp_url, self._stats[i])
            for i, camera in enumerate(start.cameras)
        ]

    def run(self) -> int:
        for number in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, number, self._loop.quit)
        threading.Thread(target=self._read_orders, daemon=True).start()
        if not self._play():
            return self._code
        bus = self._pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_message)
        GLib.timeout_add_seconds(1, self._every_second)
        self._start_readers()
        self._loop.run()
        return self._code

    def _play(self) -> bool:
        """Starts the graph. nvinferserver waits for Triton in there, without a limit of its own."""
        results: list[Any] = []

        def start() -> None:
            try:
                self._set_batch_size()
                if not self._ended.is_set():
                    results.append(self._set_playing())
            except batch.TooLarge as e:
                results.append(e)

        thread = threading.Thread(target=start, daemon=True)
        thread.start()
        began = reported = time.monotonic()
        while thread.is_alive():
            thread.join(0.1)
            now = time.monotonic()
            if self._ended.is_set():
                return False
            if now - reported > 1:  # or the supervisor takes this process for dead
                reported = now
                self._report_stats(now)
            if now - began > PLAYING_TIMEOUT:
                self._fail(
                    f"Triton could not run the model '{self._model}' "
                    f"(not ready within {PLAYING_TIMEOUT:g} s)."
                )
                return False
        if self._ended.is_set():
            return False
        if results and isinstance(results[0], batch.TooLarge):
            self._fail(self._too_large(self._settings.batch_size, results[0].limit))
            return False
        if not results or results[0] == Gst.StateChangeReturn.FAILURE:
            message = self._pipe.get_bus().pop_filtered(Gst.MessageType.ERROR)
            self._fail(self._explain(message) if message else "The pipeline did not start.")
            return False
        return True

    def _limit(self) -> int:
        return batch.ask(self._triton_url, self._start.model)

    def _set_batch_size(self) -> None:
        asked = self._settings.batch_size
        size = batch.choose(asked, len(self._start.cameras), self._limit, self._ended)
        # nvinferserver divides larger batches itself.
        self._infer.set_property("batch-size", size)
        used = self._infer.get_property("batch-size")
        how = "set in the pipeline" if asked else "chosen automatically"
        sys.stderr.write(f"batch size {used}, {how}\n")

    def _set_playing(self) -> Any:
        return self._pipe.set_state(Gst.State.PLAYING)

    def _start_readers(self) -> None:
        self._reading_since = time.monotonic()
        for reader in self._readers:
            reader.start()

    # Called by the camera threads

    def running_time(self) -> int:
        clock = self._pipe.get_clock()
        return int(clock.get_time() - self._pipe.get_base_time()) if clock else 0

    def inference_is_late(self) -> bool:
        return self._timer.is_late(time.monotonic())

    def add_decoder(self, index: int, codec: str) -> Any:
        """On the first frame of a camera: only then its codec is known."""
        return self._decoders.add(index, codec)

    def remove_decoder(self, index: int) -> bool:
        return self._decoders.remove(index)

    # The graph

    def _make(self, factory: str, name: str, **properties: object) -> Any:
        element = Gst.ElementFactory.make(factory, name)
        if element is None:
            raise RuntimeError(f"The GStreamer element {factory} is not available.")
        for key, value in properties.items():
            key = key.rstrip("_").replace("_", "-")
            if isinstance(value, str) and key != "config-file-path":
                Gst.util_set_object_arg(element, key, value)
            else:
                element.set_property(key, value)
        self._pipe.add(element)
        return element

    @staticmethod
    def _make_decoder(name: str) -> Any:
        decoder = Gst.ElementFactory.make("nvv4l2decoder", name)
        if decoder is None:
            raise RuntimeError("The GStreamer element nvv4l2decoder is not available.")
        return decoder

    def _build(self, config_path: str) -> None:
        settings, cameras = self._settings, len(self._start.cameras)
        width, height, port = settings.width, settings.height, settings.output_rtsp_port
        self._pipe = Gst.Pipeline.new("pipeline")
        self._mux = self._make(
            "nvstreammux",
            "mux",
            batch_size=cameras,
            width=width,
            height=height,
            live_source=True,
            enable_padding=True,
            # Must be set: without it one silent camera holds back all the others.
            batched_push_timeout=40_000,
        )
        self._decoders = Decoders(self._pipe, self._mux, self._make_decoder)
        self._infer = infer = self._make(
            "nvinferserver",
            "infer",
            config_file_path=config_path,
            interval=settings.infer_interval,
        )
        infer.get_static_pad("sink").add_probe(
            Gst.PadProbeType.BUFFER, self._probe(self._on_infer_in)
        )
        infer.get_static_pad("src").add_probe(
            Gst.PadProbeType.BUFFER, self._probe(self._on_infer_out)
        )
        chain = [self._mux, infer]
        if settings.tracker_enabled:
            tracker = self._make(
                "nvtracker",
                "tracker",
                ll_lib_file=f"{DEEPSTREAM}/lib/libnvds_nvmultiobjecttracker.so",
                ll_config_file=TRACKERS[settings.tracker],
            )
            chain.append(tracker)
        chain[-1].get_static_pad("src").add_probe(
            Gst.PadProbeType.BUFFER, self._probe(self._on_result)
        )
        side = grid(cameras)
        chain += [
            self._make("queue", "qosd", max_size_buffers=4, max_size_bytes=0, max_size_time=0),
            self._make(
                "nvmultistreamtiler",
                "tiler",
                rows=side,
                columns=side,
                width=width,
                height=height,
            ),
            self._make("nvdsosd", "osd"),
            self._make("nvvideoconvert", "convert"),
            self._make("capsfilter", "caps", caps="video/x-raw(memory:NVMM),format=NV12"),
            self._make(
                "nvv4l2h264enc",
                "encoder",
                bitrate=bitrate(width, height),
                insert_sps_pps=True,
                iframeinterval=25,
                idrinterval=25,
                tuning_info_id="UltraLowLatencyPreset",
            ),
            self._make("h264parse", "parse"),
            self._make("rtph264pay", "pay", pt=96, config_interval=1, mtu=1200),
            self._make("udpsink", "sink", host="127.0.0.1", port=port, sync=False, async_=False),
        ]
        for a, b in itertools.pairwise(chain):
            if not a.link(b):
                raise RuntimeError(f"Cannot link {a.name} to {b.name}.")
        self._serve(port)

    def _serve(self, port: int) -> None:
        """One encoder for everyone who watches: the RTSP server only repeats its packets.

        They come over UDP inside the container, on the same number as the RTSP port over TCP: that
        one belongs to this pipeline alone.
        """
        self._server = GstRtspServer.RTSPServer.new()
        self._server.set_service(str(port))
        factory = GstRtspServer.RTSPMediaFactory.new()
        factory.set_launch(
            f"( udpsrc port={port} address=127.0.0.1 buffer-size=2097152 "
            'caps="application/x-rtp,media=video,clock-rate=90000,encoding-name=H264,payload=96" '
            "! rtph264depay ! h264parse ! rtph264pay name=pay0 pt=96 config-interval=1 )"
        )
        factory.set_shared(True)
        factory.set_latency(0)
        self._server.get_mount_points().add_factory("/live", factory)
        if not self._server.attach(None):
            raise RuntimeError(f"Cannot listen on RTSP port {port}.")

    # Called for every batch, by GStreamer's threads

    def _probe(self, handle: Callable[[Any], None]) -> Callable[[Any, Any], Any]:
        """Whatever goes wrong with one batch, the video must go on."""

        def probe(_pad: Any, info: Any) -> Any:
            try:
                handle(info.get_buffer())
            except Exception as e:
                if not self._probe_failed:
                    self._probe_failed = True
                    sys.stderr.write(f"cannot handle a batch: {type(e).__name__}: {e}\n")
            return Gst.PadProbeReturn.OK

        return probe

    def _on_infer_in(self, buffer: Any) -> None:
        self._timer.enter(buffer.pts, time.monotonic())

    def _on_infer_out(self, buffer: Any) -> None:
        # The hash of a PyGObject buffer is its address.
        inferred = not self._settings.infer_interval or bool(
            self._library.cv_batch_inferred(hash(buffer))
        )
        self._timer.leave(buffer.pts, time.monotonic(), inferred)

    def _on_result(self, buffer: Any) -> None:
        now, ts = time.monotonic(), round(time.time(), 3)
        text = self._library.cv_batch(
            hash(buffer),
            self._settings.width,
            self._settings.height,
            self._min_score,
            grid(len(self._stats)),
            *self._followed,
        )
        if text is None:
            return
        frames = json.loads(text)
        for frame in frames:
            self._stats[frame["source"]].came_out(frame["pts"], now)
            frame["inferred"] |= not self._settings.infer_interval
        if frames and not self._running:
            self._running = True
            self._report(type="started")
        camera_ids = [stats.camera_id for stats in self._stats]
        if events := detection_events(frames, self._start.pipeline_id, camera_ids, ts):
            self._report(type="events", events=events)

    # The main loop

    def _every_second(self) -> bool:
        now = time.monotonic()
        self._report_stats(now)
        if self._timer.is_stuck(now):
            self._fail(f"Triton stopped answering for the model '{self._model}'.")
        elif (
            not self._running
            and not self._timer.has_work()
            and now - self._reading_since > FIRST_FRAME_TIMEOUT
        ):
            reasons = ", ".join(
                f"camera {stats.camera_id}: {reader.reason or 'no video received'}"
                for stats, reader in zip(self._stats, self._readers, strict=True)
            )
            self._fail(f"No video within {FIRST_FRAME_TIMEOUT} s ({reasons}).")
        return True

    def _report_stats(self, now: float) -> None:
        self._report(
            type="stats",
            cameras=[
                stats.report(now, reader.reason)
                for stats, reader in zip(self._stats, self._readers, strict=True)
            ],
            avg_inference_latency_ms=self._timer.average_ms(now),
        )

    def _on_message(self, _bus: Any, message: Any) -> None:
        if message.type == Gst.MessageType.EOS:
            self._fail("The video stream ended.")
        elif message.type == Gst.MessageType.ERROR:
            text, name = self._explain(message), message.src.get_name()
            camera = self._decoders.camera_of(name)
            if camera is None:
                self._fail(text)
            elif self._decoders.is_current(name):
                self._readers[camera].decoder_failed()

    def _read_orders(self) -> None:
        """What the supervisor sends after the start request, until it closes the pipe."""
        waiting = self._orders
        while True:
            *lines, waiting = waiting.split(b"\n")
            for line in lines:
                order = json.loads(line)
                if order["type"] == "display":
                    self._min_score = order["min_score"]
                    self._followed = self._place_of(order["follow"])
            if not (part := os.read(0, 4096)):
                break
            waiting += part
        self._ended.set()
        GLib.idle_add(self._loop.quit)

    def _place_of(self, follow: dict[str, int] | None) -> tuple[int, int]:
        """The number of the camera in the batch, and the track."""
        if follow is None:
            return NOBODY
        ids = [camera.id for camera in self._start.cameras]
        return ids.index(follow["camera_id"]), follow["track_id"]

    @property
    def _model(self) -> str:
        return self._start.model.triton_model_name

    def _explain(self, message: Any) -> str:
        error, debug = message.parse_error()
        name = message.src.get_name()
        sys.stderr.write(f"error from {name}: {error.message} {debug}\n")
        if name == "infer":
            # Triton may not have answered before, or has loaded the model with another limit.
            with contextlib.suppress(batch.NoAnswer):
                limit = self._limit()
                size = self._infer.get_property("batch-size")
                if size > limit:
                    return self._too_large(size, limit)
            return f"Triton could not run the model '{self._model}' ({error.message})."
        return f"{name}: {error.message}"

    def _too_large(self, size: int | None, limit: int) -> str:
        return (
            f"The batch size {size} is too large: the model '{self._model}' takes at "
            f"most {limit}. Set the batch size to at most {limit}, or leave it empty. Then start "
            "the pipeline again."
        )

    def _fail(self, text: str) -> None:
        self._report(type="error", error=text)
        self._code = 1
        self._loop.quit()

    def _report(self, **report: object) -> None:
        with self._out_lock:
            self._out.write(json.dumps(report, separators=(",", ":")) + "\n")


def main() -> None:
    # The reports get stdout for themselves. What libraries print goes to stderr.
    out = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)
    # Unbuffered, so that nothing is left for the thread that waits for the end of stdin.
    data = b""
    while b"\n" not in data:
        if not (part := os.read(0, 65536)):
            os._exit(0)
        data += part
    request, _, orders = data.partition(b"\n")
    code = 1
    try:
        Gst.init(None)
        config, triton_url = sys.argv[1:]
        code = Worker(Start.model_validate_json(request), config, triton_url, out, orders).run()
    except RuntimeError as e:
        out.write(json.dumps({"type": "error", "error": str(e)}) + "\n")
    except Exception:
        traceback.print_exc()
    # The process owns everything (GPU memory, ports): ending it frees all of it. A teardown of the
    # graph could hang, and Python's own shutdown can crash while GStreamer's threads still work.
    out.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
