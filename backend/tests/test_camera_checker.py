"""The real check against a small RTSP server on this machine."""

import base64
import contextlib
import hashlib
import re
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_network

import pytest

from app.core.errors import Invalid, Unavailable
from app.infrastructure.camera_checker import RtspCameraChecker
from app.models.camera import CameraStatus

Handler = Callable[[str], str | None]
OK = "RTSP/1.0 200 OK\r\nCSeq: 1\r\nContent-Length: 4\r\n\r\nv=0\n"


class Server:
    """Answers each request with what the handler returns, or stays silent for None."""

    def __init__(self) -> None:
        self.handler: Handler = lambda _: OK
        self.requests: list[str] = []
        self.close_after_each = False
        self.drip = False
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        with connection, contextlib.suppress(ConnectionError):
            data = b""
            while chunk := connection.recv(4096):
                data += chunk
                if data.endswith(b"\r\n\r\n"):
                    self.requests.append(data.decode())
                    data = b""
                    if self.drip:
                        connection.sendall(b"RTSP/1.0 200 OK\r\n")
                        for _ in range(20):
                            connection.sendall(b"X")
                            time.sleep(0.2)
                        return
                    answer = self.handler(self.requests[-1])
                    if answer is None:
                        time.sleep(5)
                        return
                    connection.sendall(answer.encode())
                    if self.close_after_each:
                        return

    def url(self, userinfo: str = "", path: str = "/live") -> str:
        return f"rtsp://{userinfo}127.0.0.1:{self.port}{path}"


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    yield server
    server.listener.close()


@pytest.fixture
def checker() -> RtspCameraChecker:
    return RtspCameraChecker(1, (ip_network("127.0.0.0/8"),))


def test_online(server: Server, checker: RtspCameraChecker) -> None:
    result = checker.check(server.url())
    assert (result.status, result.reason) == (CameraStatus.ONLINE, None)
    assert server.requests[0].startswith(f"DESCRIBE {server.url()} RTSP/1.0\r\n")


def refuse(challenge: str) -> str:
    return f"RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n{challenge}\r\n\r\n"


@pytest.mark.parametrize("close_after_each", [False, True])
def test_basic_password(server: Server, checker: RtspCameraChecker, close_after_each: bool) -> None:
    good = "Authorization: Basic " + base64.b64encode(b"user:p@ss").decode()
    server.close_after_each = close_after_each
    server.handler = lambda r: OK if good in r else refuse('WWW-Authenticate: Basic realm="x"')
    assert checker.check(server.url("user:p%40ss@")).status == CameraStatus.ONLINE
    # The password is only sent when asked for, and never as part of the address.
    assert "Authorization" not in server.requests[0]
    assert "p%40ss" not in "".join(server.requests)
    assert "password" in str(checker.check(server.url("user:wrong@")).reason)


@pytest.mark.parametrize(
    ("algorithm", "digest"),
    [("", hashlib.md5), ("algorithm=MD5, ", hashlib.md5), ("algorithm=SHA-256, ", hashlib.sha256)],
)
@pytest.mark.parametrize("qop", ["", ', qop="auth"'])
def test_digest_password(
    server: Server,
    checker: RtspCameraChecker,
    algorithm: str,
    digest: Callable[..., object],
    qop: str,
) -> None:
    def h(value: str) -> str:
        return digest(value.encode()).hexdigest()  # type: ignore[attr-defined, no-any-return]

    def handler(request: str) -> str:
        fields = dict(re.findall(r'(\w+)="?([^",\r]+)"?', request.partition("Digest ")[2]))
        a1, a2 = h("user:cam, 1:secret"), h(f"DESCRIBE:{server.url()}")
        middle = f"n1:{fields.get('nc')}:{fields.get('cnonce')}:auth" if qop else "n1"
        if fields.get("response") == h(f"{a1}:{middle}:{a2}"):
            return OK
        # Cameras often offer both; the password must then not travel in clear text.
        return refuse(
            'WWW-Authenticate: Basic realm="cam, 1"\r\n'
            f'WWW-Authenticate: Digest {algorithm}realm="cam, 1", nonce="n1"{qop}'
        )

    server.handler = handler
    assert checker.check(server.url("user:secret@")).status == CameraStatus.ONLINE
    assert "Basic" not in "".join(server.requests)
    assert checker.check(server.url("user:wrong@")).status == CameraStatus.OFFLINE


def test_reasons_differ(server: Server, checker: RtspCameraChecker) -> None:
    reasons = set()
    for answer in (
        refuse('WWW-Authenticate: Basic realm="x"'),
        "RTSP/1.0 404 Not Found\r\n\r\n",
        "RTSP/1.0 500 Oops\r\n\r\n",
        "HTTP/1.1 200 OK\r\n\r\n",
        None,
    ):
        server.handler = lambda _, answer=answer: answer
        result = checker.check(server.url())
        assert result.status == CameraStatus.OFFLINE
        reasons.add(result.reason)
    server.listener.close()
    reasons.add(checker.check("rtsp://127.0.0.1:1/live").reason)
    reasons.add(checker.check("rtsp://does-not-exist.invalid/live").reason)
    assert None not in reasons
    assert len(reasons) == 7


def test_slow_drip_cannot_exceed_the_timeout(server: Server, checker: RtspCameraChecker) -> None:
    """Every read succeeds in time, only the whole answer never ends."""
    server.drip = True
    started = time.monotonic()
    result = checker.check(server.url())
    assert "did not answer" in str(result.reason)
    assert time.monotonic() - started < 1.5


def test_silent_camera(server: Server, checker: RtspCameraChecker) -> None:
    server.handler = lambda _: None
    started = time.monotonic()
    assert "did not answer" in str(checker.check(server.url()).reason)
    assert time.monotonic() - started < 1.5


def test_slow_name_lookup_counts_towards_the_timeout(
    checker: RtspCameraChecker, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(*_: object, **__: object) -> list[object]:
        time.sleep(3)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    started = time.monotonic()
    result = checker.check("rtsp://camera.example/live")
    assert time.monotonic() - started < 1.5
    assert result.status == CameraStatus.OFFLINE


def test_simultaneous_checks_are_limited(server: Server, checker: RtspCameraChecker) -> None:
    server.handler = lambda _: None

    def attempt(_: int) -> str:
        try:
            return str(checker.check(server.url()).status)
        except Unavailable as error:
            return error.code

    with ThreadPoolExecutor(30) as pool:
        results = list(pool.map(attempt, range(30)))
    assert results.count("offline") == 16
    assert results.count("too_many_checks") == 14
    server.handler = lambda _: OK
    assert checker.check(server.url()).status == CameraStatus.ONLINE


def test_own_services_are_refused(server: Server) -> None:
    checker = RtspCameraChecker(1, (ip_network("0.0.0.0/0"),), ("LocalHost",))
    for host in ("localhost", "127.0.0.1"):
        with pytest.raises(Invalid) as error:
            checker.check(f"rtsp://{host}:{server.port}/live")
        assert error.value.code == "camera_address_not_allowed"


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "169.254.169.254", "8.8.8.8", "[::1]", "[::ffff:127.0.0.1]", "localhost"]
)
def test_address_outside_the_allowed_networks(host: str) -> None:
    checker = RtspCameraChecker(1, (ip_network("10.0.0.0/8"),))
    with pytest.raises(Invalid) as error:
        checker.check(f"rtsp://{host}/live")
    assert error.value.code == "camera_address_not_allowed"
