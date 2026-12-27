"""The real check against a small RTSP server on this machine."""

import base64
import contextlib
import hashlib
import re
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_network
from typing import Any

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
    reasons.add(checker.check("rtsp://does-not-exist.invalid/live").reason)
    assert None not in reasons
    assert len(reasons) == 6


@pytest.mark.skipif(sys.platform == "win32", reason="Windows takes 2 s to refuse a connection")
def test_nobody_listens(checker: RtspCameraChecker) -> None:
    result = checker.check("rtsp://127.0.0.1:1/live")
    assert "refused" in str(result.reason)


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


@pytest.mark.parametrize(
    "host",
    [
        "169.254.169.254",
        "100.100.100.200",
        "168.63.129.16",
        "[fd00:ec2::254]",
        "[fd20:ce::254]",
        # The IPv4 ones inside IPv6: mapped, compatible, NAT64 (public and private prefix), 6to4.
        "[::ffff:169.254.169.254]",
        "[::ffff:100.100.100.200]",
        "[::ffff:168.63.129.16]",
        "[::169.254.169.254]",
        "[64:ff9b::a9fe:a9fe]",
        "[64:ff9b::6464:64c8]",
        "[64:ff9b::a83f:8110]",
        "[64:ff9b:1::a9fe:a9fe]",
        "[64:ff9b:1:a9fe:a9:fe00::]",
        "[64:ff9b:1:a9:fe:a9fe::]",
        "[64:ff9b:1:0:a9:fea9:fe00:0]",
        "[2002:a9fe:a9fe::1]",
        "[2002:6464:64c8::1]",
        "[2002:a83f:8110::1]",
    ],
)
def test_cloud_metadata_is_never_allowed(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def connect(*_: Any, **__: Any) -> socket.socket:
        raise ConnectionRefusedError  # nothing leaves this computer

    monkeypatch.setattr(socket, "create_connection", connect)
    checker = RtspCameraChecker(1, (ip_network("0.0.0.0/0"), ip_network("::/0")))
    with pytest.raises(Invalid) as error:
        checker.check(f"rtsp://{host}/live")
    assert error.value.code == "camera_address_not_allowed"


def test_a_name_with_one_metadata_address_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def lookup(*_: Any, **__: Any) -> list[Any]:
        return [(0, 0, 0, "", (address, 0)) for address in ("10.0.0.1", "fd00:ec2::254")]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    checker = RtspCameraChecker(1, (ip_network("10.0.0.0/8"), ip_network("fc00::/7")))
    with pytest.raises(Invalid):
        checker.check("rtsp://camera/live")


@pytest.mark.parametrize(
    "host", ["169.254.169.253", "10.0.0.1", "[fd20:ce::253]", "[64:ff9b::a00:1]", "[2002:a00:1::1]"]
)
def test_neighbours_of_cloud_metadata(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Allowed when the operator lists them."""

    def connect(*_: Any, **__: Any) -> socket.socket:
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", connect)
    checker = RtspCameraChecker(1, (ip_network("0.0.0.0/0"), ip_network("::/0")))
    assert checker.check(f"rtsp://{host}/live").status == CameraStatus.OFFLINE


def test_a_slow_name_does_not_hide_the_other_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the gpu profile, looking up `triton` takes seconds before it fails."""
    real = socket.getaddrinfo
    triton_running = False

    def lookup(host: str, *args: Any, **kwargs: Any) -> Any:
        if host == "triton" and not triton_running:
            time.sleep(2)
            raise OSError
        known = {"triton": "10.0.0.3", "postgres": "10.0.0.4", "alias": "10.0.0.4"}
        return real(known.get(host, host), *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    checker = RtspCameraChecker(1.5, (ip_network("10.0.0.0/8"),), ("triton", "postgres"))
    for host in ("alias", "10.0.0.4"):
        with pytest.raises(Invalid):
            checker.check(f"rtsp://{host}:1/live")
    # An answer that did not come is not remembered as "has no address".
    triton_running = True
    time.sleep(1.5)
    monkeypatch.setattr(time, "monotonic", lambda now=time.monotonic: now() + 60)
    with pytest.raises(Invalid):
        checker.check("rtsp://10.0.0.3:1/live")


def test_an_own_service_that_was_never_found_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its address must not be accepted just because the first lookup is slow."""
    real, answer = socket.getaddrinfo, threading.Event()

    def lookup(host: str, *args: Any, **kwargs: Any) -> Any:
        if host == "postgres":
            answer.wait(10)
            return real("10.0.0.4", *args, **kwargs)
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    checker = RtspCameraChecker(1.5, (ip_network("10.0.0.0/8"),), ("postgres",))
    result = checker.check("rtsp://10.0.0.4:1/live")
    assert result.status == CameraStatus.UNKNOWN
    assert "just started" in str(result.reason)
    answer.set()
    with pytest.raises(Invalid):
        checker.check("rtsp://10.0.0.4:1/live")


def test_a_missing_service_does_not_block_cameras(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, calls = socket.getaddrinfo, []

    def lookup(host: str, *args: Any, **kwargs: Any) -> Any:
        if host == "triton":
            calls.append(host)
            time.sleep(0.5 if len(calls) == 1 else 5)
            raise OSError
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    checker = RtspCameraChecker(3, (ip_network("127.0.0.0/8"),), ("triton",))
    for _ in range(2):  # the second time, the next lookup does not answer in time
        assert checker.check(server.url()).status == CameraStatus.ONLINE


def test_the_backend_itself_is_refused_without_a_lookup() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # sends nothing, only chooses the local address
        own = probe.getsockname()[0]
    checker = RtspCameraChecker(1, (ip_network("0.0.0.0/0"),))
    with pytest.raises(Invalid) as error:
        checker.check(f"rtsp://{own}:1/live")
    assert "itself" in error.value.message


def test_a_silent_tls_handshake_ends_in_time(server: Server) -> None:
    checker = RtspCameraChecker(1, (ip_network("127.0.0.0/8"),))
    lookup = checker._choose_address

    def slow_lookup(*args: Any) -> Any:
        time.sleep(0.6)
        return lookup(*args)

    checker._choose_address = slow_lookup  # type: ignore[method-assign]
    real = socket.create_connection

    def slow_connect(*args: Any, **kwargs: Any) -> socket.socket:
        time.sleep(0.3)
        return real(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "create_connection", slow_connect)
        started = time.monotonic()
        result = checker.check(server.url().replace("rtsp://", "rtsps://"))
    assert "did not answer" in str(result.reason)
    assert time.monotonic() - started < 1.2
