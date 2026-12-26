"""Runs one pipeline: python -m nightglass_runtime.deepstream.worker NVINFERSERVER.pbtxt

How it talks to the supervisor is described in nightglass_runtime/engine.py.
"""

import ctypes
import itertools
import json
import os
import signal
import socket
import sys
import threading
import time
from typing import Any, TextIO

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
gi.require_version("GstRtspServer", "1.0")
from gi.repository import GLib, Gst, GstRtspServer

from nightglass_runtime.contract import Start
from nightglass_runtime.deepstream.camera import CameraReader
from nightglass_runtime.deepstream.stats import (
    CameraStats,
    InferenceTimer,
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
LIBRARY = "/app/libng_ds.so"
FIRST_FRAME_TIMEOUT = 25  # seconds
INFERENCE_TIMEOUT = 15


def load_library() -> ctypes.CDLL:
    library = ctypes.CDLL(LIBRARY)
    library.ng_batch_json.argtypes = [
        ctypes.c_void_p,
        ctypes.c_float,
        ctypes.c_float,
        ctypes.c_char_p,
        ctypes.c_int,
    ]
    return library


class Worker:
    def __init__(self, start: Start, config_path: str, out: TextIO) -> None:
        self._start, self._settings = start, start.settings
        self._out, self._out_lock = out, threading.Lock()
        self._library = load_library()
        self._json = ctypes.create_string_buffer(1 << 20)
        self._loop = GLib.MainLoop()
        self._code = 0
        self._running = False
        self._created = time.monotonic()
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
        threading.Thread(target=self._wait_for_stop, daemon=True).start()
        bus = self._pipe.get_bus()
        if self._pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            message = bus.pop_filtered(Gst.MessageType.ERROR)
            self._fail(self._explain(message) if message else "The pipeline did not start.")
            return self._code
        bus.add_signal_watch()
        bus.connect("message", self._on_message)
        GLib.timeout_add_seconds(1, self._every_second)
        for reader in self._readers:
            reader.start()
        self._loop.run()
        return self._code

    # Called by the camera threads

    def running_time(self) -> int:
        clock = self._pipe.get_clock()
        return int(clock.get_time() - self._pipe.get_base_time()) if clock else 0

    def add_decoder(self, index: int, codec: str) -> Any:
        """On a camera's first frame ever: only then its codec is known."""
        source = self._make(
            "appsrc", f"in{index}", is_live=True, format="time", max_buffers=0, max_bytes=0
        )
        caps = f"video/x-{codec},stream-format=byte-stream,alignment=au"
        source.set_property("caps", Gst.Caps.from_string(caps))
        decoder = self._make("nvv4l2decoder", f"dec{index}")
        # When inference is late, old frames go instead of piling up.
        fresh = self._make(
            "queue",
            f"fresh{index}",
            leaky="downstream",
            max_size_buffers=2,
            max_size_bytes=0,
            max_size_time=0,
        )
        source.link(decoder)
        decoder.link(fresh)
        fresh.get_static_pad("src").link(self._mux.request_pad_simple(f"sink_{index}"))
        for element in (fresh, decoder, source):
            element.sync_state_with_parent()
        return source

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

    def _build(self, config_path: str) -> None:
        settings, cameras = self._settings, len(self._start.cameras)
        width, height = settings.width, settings.height
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            udp_port: int = probe.getsockname()[1]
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
        infer = self._make(
            "nvinferserver",
            "infer",
            config_file_path=config_path,
            batch_size=settings.batch_size,
            interval=settings.infer_interval,
        )
        infer.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, self._on_infer_in)
        infer.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_infer_out)
        chain = [self._mux, infer]
        if settings.tracker_enabled:
            tracker = self._make(
                "nvtracker",
                "tracker",
                ll_lib_file=f"{DEEPSTREAM}/lib/libnvds_nvmultiobjecttracker.so",
                ll_config_file=TRACKERS[settings.tracker],
            )
            chain.append(tracker)
        chain[-1].get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._on_result)
        rows, columns = grid(cameras)
        chain += [
            self._make("queue", "qosd", max_size_buffers=4, max_size_bytes=0, max_size_time=0),
            self._make(
                "nvmultistreamtiler",
                "tiler",
                rows=rows,
                columns=columns,
                width=width,
                height=height,
            ),
            self._make("nvdsosd", "osd"),
            self._make("nvvideoconvert", "convert"),
            self._make("capsfilter", "caps", caps="video/x-raw(memory:NVMM),format=NV12"),
            self._make(
                "nvv4l2h264enc",
                "encoder",
                bitrate=4_000_000,
                insert_sps_pps=True,
                iframeinterval=25,
                idrinterval=25,
                tuning_info_id="UltraLowLatencyPreset",
            ),
            self._make("h264parse", "parse"),
            self._make("rtph264pay", "pay", pt=96, config_interval=1, mtu=1200),
            self._make(
                "udpsink", "sink", host="127.0.0.1", port=udp_port, sync=False, async_=False
            ),
        ]
        for a, b in itertools.pairwise(chain):
            if not a.link(b):
                raise RuntimeError(f"Cannot link {a.name} to {b.name}.")
        self._serve(settings.output_rtsp_port, udp_port)

    def _serve(self, port: int, udp_port: int) -> None:
        """One encoder for everyone who watches: the RTSP server only repeats its packets."""
        self._server = GstRtspServer.RTSPServer.new()
        self._server.set_service(str(port))
        factory = GstRtspServer.RTSPMediaFactory.new()
        factory.set_launch(
            f"( udpsrc port={udp_port} address=127.0.0.1 buffer-size=2097152 "
            'caps="application/x-rtp,media=video,clock-rate=90000,encoding-name=H264,payload=96" '
            "! rtph264depay ! h264parse ! rtph264pay name=pay0 pt=96 config-interval=1 )"
        )
        factory.set_shared(True)
        factory.set_latency(0)
        self._server.get_mount_points().add_factory("/live", factory)
        if not self._server.attach(None):
            raise RuntimeError(f"Cannot listen on RTSP port {port}.")

    # Called for every batch, by GStreamer's threads

    def _on_infer_in(self, _pad: Any, info: Any) -> Any:
        self._timer.enter(info.get_buffer().pts, time.monotonic())
        return Gst.PadProbeReturn.OK

    def _on_infer_out(self, _pad: Any, info: Any) -> Any:
        self._timer.leave(info.get_buffer().pts, time.monotonic())
        return Gst.PadProbeReturn.OK

    def _on_result(self, _pad: Any, info: Any) -> Any:
        now, ts = time.monotonic(), round(time.time(), 3)
        # The hash of a PyGObject buffer is its address.
        length = self._library.ng_batch_json(
            hash(info.get_buffer()),
            self._settings.width,
            self._settings.height,
            self._json,
            len(self._json),
        )
        if length < 0:
            return Gst.PadProbeReturn.OK
        frames = json.loads(self._json.raw[:length])
        for frame in frames:
            self._stats[frame["source"]].came_out(frame["pts"], now)
        if not self._running:
            self._running = True
            self._report(type="started")
        camera_ids = [stats.camera_id for stats in self._stats]
        events = detection_events(frames, self._start.pipeline_id, camera_ids, ts)
        self._report(type="events", events=events)
        return Gst.PadProbeReturn.OK

    # The main loop

    def _every_second(self) -> bool:
        now = time.monotonic()
        self._report(
            type="stats",
            cameras=[
                stats.report(now, reader.reason)
                for stats, reader in zip(self._stats, self._readers, strict=True)
            ],
            avg_inference_latency_ms=self._timer.average_ms(now),
        )
        if self._timer.silent_for(now) > INFERENCE_TIMEOUT:
            self._fail(f"Triton stopped answering for the model '{self._model}'.")
        elif not self._running and now - self._created > FIRST_FRAME_TIMEOUT:
            reasons = ", ".join(
                f"camera {stats.camera_id}: {reader.reason or 'no video received'}"
                for stats, reader in zip(self._stats, self._readers, strict=True)
            )
            self._fail(f"No video within {FIRST_FRAME_TIMEOUT} s ({reasons}).")
        return True

    def _on_message(self, _bus: Any, message: Any) -> None:
        if message.type == Gst.MessageType.ERROR:
            self._fail(self._explain(message))
        elif message.type == Gst.MessageType.EOS:
            self._fail("The video stream ended.")

    def _wait_for_stop(self) -> None:
        while os.read(0, 4096):
            pass
        GLib.idle_add(self._loop.quit)

    @property
    def _model(self) -> str:
        return self._start.model.triton_model_name

    def _explain(self, message: Any) -> str:
        error, debug = message.parse_error()
        name = message.src.name
        sys.stderr.write(f"error from {name}: {error.message} {debug}\n")
        if name == "infer":
            return f"Triton could not run the model '{self._model}' ({error.message})."
        return f"{name}: {error.message}"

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
    line = b""
    while not line.endswith(b"\n"):
        if not (part := os.read(0, 65536)):
            os._exit(0)
        line += part
    code = 1
    try:
        Gst.init(None)
        code = Worker(Start.model_validate_json(line), sys.argv[1], out).run()
    except RuntimeError as e:
        out.write(json.dumps({"type": "error", "error": str(e)}) + "\n")
    # The process owns everything (GPU memory, ports): ending it frees all of it, and a teardown
    # of the graph could hang.
    out.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
