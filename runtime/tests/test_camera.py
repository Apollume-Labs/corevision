"""The camera reader against real GStreamer and a real RTSP server."""

import socket
import socketserver
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from nightglass_runtime.deepstream.stats import CameraStats
from tests.gst import Gst, Server, other_controls, own_certificate, until

from nightglass_runtime.deepstream import camera  # isort: skip

VIDEO = "videotestsrc is-live=true ! video/x-raw,width=320,height=240,framerate=25/1 "
H264 = VIDEO + "! openh264enc gop-size=5 ! h264parse ! rtph264pay name=pay0 pt=96 "
JPEG = VIDEO + "! videoconvert ! video/x-raw,format=I420 ! jpegenc ! rtpjpegpay name=pay0 pt=26 "


@pytest.fixture(scope="module")
def server() -> Iterator[Server]:
    server = Server()
    yield server
    server.close()


@pytest.fixture(scope="module")
def secure_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    server = Server(own_certificate(tmp_path_factory.mktemp("certificate")))
    yield server
    server.close()


class FakeGraph:
    """Takes the frames instead of a decoder."""

    def __init__(self) -> None:
        self.codecs: list[str] = []
        self.removed: list[int] = []
        self.frames: list[int] = []
        self.pipes: list[Any] = []
        self.stuck = False
        self.gone = True
        self.late = False
        self.now: int | None = None
        self.data: list[bytes] = []
        self.readers: list[camera.CameraReader] = []

    def running_time(self) -> int:
        return time.monotonic_ns() if self.now is None else self.now

    def inference_is_late(self) -> bool:
        return self.late

    def add_decoder(self, index: int, codec: str) -> Any:
        pipe = Gst.parse_launch("appsrc name=in is-live=true format=time ! appsink name=out")
        sink = pipe.get_by_name("out")
        sink.set_property("sync", False)
        if self.stuck:  # nobody takes the frames, and there is no error
            sink.set_property("max-buffers", 1)
        else:
            sink.set_property("emit-signals", True)
            sink.connect("new-sample", self._on_sample)
        pipe.set_state(Gst.State.PLAYING)
        self.pipes.append(pipe)
        self.codecs.append(codec)  # last: tests wait for it, and then change this object
        return pipe.get_by_name("in")

    def remove_decoder(self, index: int) -> bool:
        if self.pipes:
            self.pipes[-1].set_state(Gst.State.NULL)
        self.removed.append(index)
        return self.gone

    def _on_sample(self, sink: Any) -> Any:
        buffer = sink.emit("pull-sample").get_buffer()
        self.data.append(buffer.extract_dup(0, buffer.get_size()))
        self.frames.append(buffer.pts)
        return Gst.FlowReturn.OK


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGraph]:
    monkeypatch.setattr(camera, "RETRY_EVERY", 0.1)
    graph = FakeGraph()
    yield graph
    # In the product they run until the process ends.
    for one in graph.readers:
        one._left_behind = camera.MAX_LEFT_BEHIND
    running = [t for t in threading.enumerate() if t.name.startswith("camera-")]

    def ended() -> bool:
        for one in graph.readers:
            one._problem = "the test is over"
        return not any(thread.is_alive() for thread in running)

    assert until(ended)
    for pipe in graph.pipes:
        pipe.set_state(Gst.State.NULL)


def reader(graph: FakeGraph, url: str) -> camera.CameraReader:
    graph.readers.append(camera.CameraReader(graph, 0, url, CameraStats(1)))
    return graph.readers[-1]


def test_frames_arrive_with_rising_timestamps(server: Server, graph: FakeGraph) -> None:
    server.serve("good", H264)
    reader(graph, server.url("good")).start()
    assert until(lambda: len(graph.frames) > 20)
    assert graph.codecs == ["h264"]
    assert graph.frames == sorted(set(graph.frames))
    assert graph.frames[-1] <= time.monotonic_ns()  # never from the future


def test_a_camera_with_a_certificate_of_its_own_plays(
    secure_server: Server, graph: FakeGraph
) -> None:
    secure_server.serve("secure", H264)
    one = reader(graph, secure_server.url("secure"))
    one.start()
    assert until(lambda: len(graph.frames) > 5), one.reason


@pytest.mark.parametrize(
    ("url", "used"),
    [
        ("rtsps://user:p%40ss@cam/s?a=b", "rtsps://user:p%40ss@cam:322/s?a=b"),
        ("rtsps://[fd00::1]/s", "rtsps://[fd00::1]:322/s"),
        ("rtsps://[fd00::1]:7441/s", "rtsps://[fd00::1]:7441/s"),
        ("rtsps://s/live", "rtsps://s:322/live"),
        ("rtsps://cam:/s", "rtsps://cam:322/s"),
        ("rtsp://cam/s", "rtsp://cam/s"),
    ],
)
def test_the_port_is_the_one_that_was_checked(url: str, used: str) -> None:
    assert camera.with_port(url) == used


@pytest.mark.parametrize("connected", [False, True])
def test_every_session_frees_its_pipeline(
    server: Server, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch, connected: bool
) -> None:
    server.serve("leak", H264)
    monkeypatch.setattr(camera, "OFFLINE_AFTER", 1.0)
    if connected:
        # Ends the session although video is arriving.
        monkeypatch.setattr(camera.CameraReader, "_on_sample", lambda *_a: Gst.FlowReturn.EOS)
        url = server.url("leak")
    else:
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            url = f"rtsp://127.0.0.1:{unused.getsockname()[1]}/x"
    made, freed = [0], [0]
    new = Gst.Pipeline.new

    def counted(name: str | None) -> Any:
        pipe = new(name)
        made[0] += 1
        pipe.weak_ref(lambda: freed.__setitem__(0, freed[0] + 1))
        return pipe

    monkeypatch.setattr(Gst.Pipeline, "new", counted)
    one = reader(graph, url)
    for _ in range(5):
        one._session()
    assert made[0] == 5
    assert until(lambda: freed[0] == 5, 5), f"{freed[0]} of 5 freed"


@pytest.fixture(scope="module", params=["", "basic", "digest"])
def camera_with_login(request: pytest.FixtureRequest) -> Iterator[Server]:
    server = Server(login=request.param or None)
    server.serve("s", H264)
    yield server
    server.close()


@pytest.mark.parametrize(
    ("session", "media"),
    [
        ("*", "stream=0"),
        ("rtsp://{address}/s", "stream=0"),
        ("rtsp://127.0.0.1/s", "stream=0"),  # without the port, or another one
        ("rtsp://192.0.2.7:554/s/", "stream=0"),  # its address behind NAT
        ("rtsp://camera.invalid/s", "rtsp://camera.invalid/s/stream=0"),
        ("*", "rtsp://192.0.2.7:554/s/stream=0"),
    ],
)
def test_a_camera_that_writes_its_address_in_another_way_plays(
    camera_with_login: Server, graph: FakeGraph, session: str, media: str
) -> None:
    with other_controls(camera_with_login, session, media) as address:
        one = reader(graph, f"rtsp://{camera_with_login.user}{address}/s")
        one.start()
        assert until(lambda: len(graph.frames) > 5, 8), one.reason
        one._left_behind = camera.MAX_LEFT_BEHIND
        one._problem = "the test is over"
        assert until(lambda: not any(t.name == "camera-0" for t in threading.enumerate()))


SDP = (
    "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=control:*\r\n"
    "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:one\r\n"
)
ANSWERS = {
    "OPTIONS": "Public: DESCRIBE, SETUP, PLAY\r\n\r\n",
    "DESCRIBE": f"Content-Type: application/sdp\r\nContent-Length: {len(SDP)}\r\n\r\n{SDP}",
    "SETUP": "Session: 1\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n",
}


@pytest.mark.parametrize("at", ["OPTIONS", "DESCRIBE", "SETUP", "PLAY"])
def test_a_camera_that_sends_on_to_another_address_is_not_followed(
    graph: FakeGraph, monkeypatch: pytest.MonkeyPatch, at: str
) -> None:
    monkeypatch.setattr(camera, "OFFLINE_AFTER", 2.0)
    received: list[bytes] = []
    asked: list[str] = []

    class Other(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            received.extend(self.rfile)

    class Camera(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            while lines := list(iter(lambda: self.rfile.readline().strip(), b"")):
                number = next(line for line in lines if line.startswith(b"CSeq")).decode()
                method = lines[0].split()[0].decode()
                asked.append(method)
                status, rest = "200 OK", ANSWERS.get(method, "\r\n")
                if method == at:
                    status = "302 Moved"
                    rest = f"Location: rtsp://127.0.0.1:{other.server_address[1]}/s\r\n\r\n"
                self.wfile.write(f"RTSP/1.0 {status}\r\n{number}\r\n{rest}".encode())

    local = ("127.0.0.1", 0)
    with (
        socketserver.ThreadingTCPServer(local, Other) as other,
        socketserver.ThreadingTCPServer(local, Camera) as camera_,
    ):
        for one in (other, camera_):
            threading.Thread(target=one.serve_forever, daemon=True).start()
        reader_ = reader(graph, f"rtsp://user:p%40ss@127.0.0.1:{camera_.server_address[1]}/s")
        reader_._session()
        for one in (other, camera_):
            one.shutdown()
    assert at in asked
    if at != "SETUP":  # there GStreamer does not follow
        assert reader_.reason == "the camera sends on to another address"
    assert received == []


def test_an_unsupported_codec_has_its_own_reason(server: Server, graph: FakeGraph) -> None:
    server.serve("jpeg", JPEG)
    one = reader(graph, server.url("jpeg"))
    one._session()
    assert one.reason == "unsupported video codec"
    assert graph.codecs == []


def test_another_codec_gets_a_new_decoder(server: Server, graph: FakeGraph) -> None:
    server.serve("changed", H264)
    one = reader(graph, server.url("changed"))
    one._codec, one._appsrc = "h265", object()  # as after a session with H.265
    one._session()
    assert one.reason == "the camera changed its video codec"
    one._replace_decoder()
    assert graph.removed == [0]
    one.start()
    assert until(lambda: len(graph.frames) > 5)
    assert graph.codecs == ["h264"]


def test_a_failed_decoder_is_replaced(server: Server, graph: FakeGraph) -> None:
    server.serve("broken", H264)
    one = reader(graph, server.url("broken"))
    one.start()
    assert until(lambda: len(graph.frames) > 5)
    one.decoder_failed()
    assert until(lambda: graph.codecs == ["h264", "h264"])
    assert graph.removed == [0]
    before = len(graph.frames)
    assert until(lambda: len(graph.frames) > before + 5)
    assert one._reason == "the video cannot be decoded"


def test_a_decoder_that_hangs_without_an_error_is_replaced(
    server: Server, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(camera, "STUCK_AFTER", 1.0, raising=False)
    server.serve("stuck", H264)
    graph.stuck = True
    one = reader(graph, server.url("stuck"))
    one.start()
    assert until(lambda: graph.codecs == ["h264"])
    graph.stuck = False
    assert until(lambda: graph.codecs == ["h264", "h264"])
    assert graph.removed == [0]
    assert until(lambda: len(graph.frames) > 5)
    assert one._reason == "the video cannot be decoded"


def test_a_hang_is_found_when_the_session_ends_before_the_queue_is_full(
    server: Server, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(camera, "STUCK_AFTER", 1.0)
    server.serve("halffull", H264)
    graph.stuck = True
    one = reader(graph, server.url("halffull"))
    one.start()
    assert until(lambda: one._appsrc and one._appsrc.get_property("current-level-buffers") >= 5)
    one._problem = "the camera ended the stream"
    graph.stuck = False
    assert until(lambda: graph.codecs == ["h264", "h264"])
    assert until(lambda: len(graph.frames) > 5)


def test_a_decoder_that_waits_for_inference_is_kept(
    server: Server, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(camera, "STUCK_AFTER", 0.5)
    monkeypatch.setattr(camera, "OFFLINE_AFTER", 1.0)
    server.serve("late", H264)
    graph.stuck = graph.late = True
    one = reader(graph, server.url("late"))
    one.start()
    assert until(lambda: one._skipping and one._seen_key_frame)
    time.sleep(2)
    assert graph.removed == []
    assert one.reason == "the model does not answer"


def test_a_camera_that_keeps_breaking_decoders_is_given_up(
    server: Server, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(camera, "STUCK_AFTER", 0.5)
    server.serve("breaking", H264)
    graph.stuck, graph.gone = True, False
    one = reader(graph, server.url("breaking"))
    thread = threading.Thread(target=one._run, daemon=True)
    thread.start()
    thread.join(20)
    assert not thread.is_alive()
    assert graph.removed == [0] * camera.MAX_LEFT_BEHIND
    assert one.reason == "the video decoder stopped, start the pipeline again"


def test_a_failure_between_two_sessions_is_not_forgotten(server: Server, graph: FakeGraph) -> None:
    server.serve("between", H264)
    one = reader(graph, server.url("between"))
    one._codec, one._appsrc = "h264", object()  # as after a session
    one.decoder_failed()
    one.start()
    assert until(lambda: len(graph.frames) > 5)
    assert (graph.removed, graph.codecs) == ([0], ["h264"])


class FakeSink:
    def __init__(self) -> None:
        self.sample: Any = None

    def emit(self, _signal: str) -> Any:
        return self.sample

    def frame(self, data: bytes, pts: int) -> None:
        buffer = Gst.Buffer.new_wrapped(data)
        buffer.pts = pts
        caps = Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au")
        self.sample = Gst.Sample.new(buffer, caps, None, None)


def test_missing_parameter_sets_are_added_to_key_frames(graph: FakeGraph) -> None:
    one, sink = reader(graph, "rtsp://unused"), FakeSink()
    sets, own, key = b"\0\0\0\1\x67A\0\0\0\1\x68B", b"\0\0\0\1\x67C", b"\0\0\0\1\x65D"
    one._parameter_sets = sets
    for i, data in enumerate((key, own + key)):
        sink.frame(data, i * 40_000_000)
        one._on_sample(sink, "h264")
    assert until(lambda: len(graph.data) == 2)
    assert graph.data == [sets + key, own + key]


def test_late_frames_keep_their_distance(graph: FakeGraph) -> None:
    one, sink = reader(graph, "rtsp://unused"), FakeSink()
    # A frame every 40 ms. The second one is late, the last one was quicker than all before.
    for pts, arrival in ((0, 100), (40, 250), (80, 260), (120, 210)):
        sink.frame(b"\0\0\0\1\x65", pts * 1_000_000)
        graph.now = arrival * 1_000_000
        one._on_sample(sink, "h264")
    assert until(lambda: len(graph.frames) == 4)
    assert [pts // 1_000_000 for pts in graph.frames] == [100, 140, 180, 210]


def test_a_missing_stream(server: Server, graph: FakeGraph) -> None:
    one = reader(graph, server.url("nothing"))
    one._session()
    assert one.reason == "stream not found"
