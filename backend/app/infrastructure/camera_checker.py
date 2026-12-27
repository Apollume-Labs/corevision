"""Ask a camera over RTSP whether its stream can be opened."""

import base64
import hashlib
import re
import secrets
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address
from typing import Protocol
from urllib.parse import SplitResult, unquote

from app.core.camera_url import parse_camera_url
from app.core.errors import Invalid, Unavailable
from app.infrastructure.cloud_metadata import is_cloud_metadata
from app.models.camera import CameraStatus

Address = IPv4Address | IPv6Address

DEFAULT_PORTS = {"rtsp": 554, "rtsps": 322}
MAX_RESPONSE = 64 * 1024
MAX_CHECKS = 16  # of the 40 threads that serve requests
MAX_LOOKUPS = 32  # more than checks, as slow ones outlive their check


@dataclass(frozen=True)
class CheckResult:
    status: CameraStatus
    reason: str | None = None


class CameraChecker(Protocol):
    def check(self, url: str) -> CheckResult:
        """Raises Invalid for a forbidden address, Unavailable when too many checks are running."""


class _TooEarly(Exception):
    """Our own services are not known yet, so this could be the address of one."""


class _Offline(Exception):
    pass


class RtspCameraChecker:
    def __init__(
        self,
        timeout: float,
        allowed: tuple[IPv4Network | IPv6Network, ...],
        own_hosts: tuple[str, ...] = (),
    ) -> None:
        self._timeout = timeout
        self._allowed = allowed
        self._own_services = {host.lower(): _Service(host) for host in own_hosts}
        for service in self._own_services.values():
            service.refresh()  # so that the answers are there for the first camera
        self._slots = threading.BoundedSemaphore(MAX_CHECKS)
        self._lookups = threading.BoundedSemaphore(MAX_LOOKUPS)

    def check(self, url: str) -> CheckResult:
        try:
            parts = parse_camera_url(url)
        except ValueError as error:  # saved by an older version
            return CheckResult(CameraStatus.OFFLINE, f"The saved address {error}.")
        # Checks wait on the network. Without a limit they could use up every worker thread.
        if not self._slots.acquire(blocking=False):
            raise _too_many_checks()
        try:
            return self._check(parts)
        finally:
            self._slots.release()

    def _check(self, parts: SplitResult) -> CheckResult:
        deadline = time.monotonic() + self._timeout
        try:
            address = self._choose_address(parts, deadline)
            _Conversation(parts, address, deadline).describe()
        except _TooEarly:
            reason = "Not checked yet, because Nightglass has just started. Check it again."
            return CheckResult(CameraStatus.UNKNOWN, reason)
        except _Offline as error:
            return CheckResult(CameraStatus.OFFLINE, str(error))
        except TimeoutError:
            reason = f"The camera did not answer within {self._timeout:g} seconds."
            return CheckResult(CameraStatus.OFFLINE, reason)
        except ConnectionRefusedError:
            return CheckResult(CameraStatus.OFFLINE, "The connection was refused.")
        except ssl.SSLError:
            return CheckResult(CameraStatus.OFFLINE, "The secure connection (TLS) failed.")
        except OSError:
            return CheckResult(CameraStatus.OFFLINE, "The connection failed.")
        return CheckResult(CameraStatus.ONLINE)

    def _choose_address(self, parts: SplitResult, deadline: float) -> tuple[str, int]:
        """Look the name up once and connect to that address, so it cannot change in between."""
        host = parts.hostname or ""
        found = [] if host.rstrip(".") in self._own_services else self._look_up(host, deadline)
        if found is None:
            raise _Offline("The host name could not be found.")
        if any(map(is_cloud_metadata, found)):
            raise Invalid(
                "camera_address_not_allowed",
                "This is a metadata address of a cloud provider, which is never allowed.",
            )
        allowed = [address for address in found if not self._is_own(address, deadline)]
        if not allowed:
            raise Invalid("camera_address_not_allowed", "This is a service of Nightglass itself.")
        for address in allowed:
            if any(address in network for network in self._allowed):
                return str(address), parts.port or DEFAULT_PORTS[parts.scheme]
        raise Invalid(
            "camera_address_not_allowed",
            "This address is outside the networks allowed by CAMERA_ALLOWED_NETWORKS.",
        )

    def _is_own(self, address: Address, deadline: float) -> bool:
        if _is_this_machine(address):
            return True
        # Ask for all at once, then wait: names that do not exist can take long.
        services = self._own_services.values()
        for service in services:
            service.refresh()
        until = min(deadline, time.monotonic() + 1)
        known = [s.addresses(until if s.was_found_out else deadline) for s in services]
        if any(address in addresses for addresses in known if addresses is not None):
            return True
        if None in known:
            raise _TooEarly
        return False

    def _look_up(self, host: str, deadline: float) -> list[Address] | None:
        """getaddrinfo has no timeout, so it runs in a thread that can be left behind."""
        if not self._lookups.acquire(blocking=False):
            raise _too_many_checks()
        found: list[Address] = []
        done = threading.Event()

        def run() -> None:
            try:
                found.extend(_resolve(host))
            finally:
                self._lookups.release()
                done.set()

        threading.Thread(target=run, daemon=True).start()
        if not done.wait(max(deadline - time.monotonic(), 0)):
            raise TimeoutError
        return found or None


class _Service:
    """The addresses of one of our own services, looked up again when older than 30 s."""

    def __init__(self, host: str) -> None:
        self._host = host
        self._lock = threading.Lock()
        self._known: list[Address] | None = None  # None: never answered yet
        self._expires = 0.0
        self._answered = threading.Event()
        self._answered.set()

    @property
    def was_found_out(self) -> bool:
        """Also true when the answer was that the service does not exist."""
        return self._known is not None

    def refresh(self) -> None:
        with self._lock:
            if self._answered.is_set() and time.monotonic() >= self._expires:
                self._answered.clear()
                threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            self._known = _resolve(self._host)
            # Without an address the service is not running, but it can start at any time.
            self._expires = time.monotonic() + 30 if self._known else 0
        finally:
            self._answered.set()

    def addresses(self, until: float) -> list[Address] | None:
        """Without an answer in time, the last known ones. The lookup goes on for the next check."""
        self._answered.wait(max(until - time.monotonic(), 0))
        return self._known


def _resolve(host: str) -> list[Address]:
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    return [_plain(str(sockaddr[0])) for *_, sockaddr in found]


def _is_this_machine(address: Address) -> bool:
    """Whether a connection to it would come from the same address. Sends nothing.

    Loopback is left to CAMERA_ALLOWED_NETWORKS, which does not contain it by default.
    """
    if address.is_loopback:
        return False
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((str(address), 9))
            return ip_address(probe.getsockname()[0]) == address
    except OSError:
        return False


def _plain(text: str) -> Address:
    address = ip_address(text)
    return getattr(address, "ipv4_mapped", None) or address


def _too_many_checks() -> Unavailable:
    return Unavailable("too_many_checks", "Too many camera checks at once. Try again in a moment.")


class _Conversation:
    """DESCRIBE, with a login when the camera asks for one."""

    def __init__(self, parts: SplitResult, address: tuple[str, int], deadline: float) -> None:
        self._parts = parts
        self._address = address
        self._deadline = deadline
        # The address without user and password.
        self._url = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()
        self._sequence = 0

    def describe(self) -> None:
        with self._connect() as connection:
            status, headers = self._request(connection)
            if status == 401 and self._parts.username is not None:
                login = self._login(headers)
                try:
                    status, _ = self._request(connection, login)
                except ConnectionError:
                    # Some cameras close the connection after asking for a login.
                    with self._connect() as second:
                        status, _ = self._request(second, login)
        if status in (401, 403):
            raise _Offline("The camera refused the user name or password.")
        if status == 404:
            raise _Offline("The camera answered, but has no stream at this path.")
        if status != 200:
            raise _Offline(f"The camera answered with RTSP status {status}.")

    def _connect(self) -> socket.socket:
        connection = socket.create_connection(self._address, timeout=self._remaining())
        if self._parts.scheme != "rtsps":
            return connection
        # Cameras use self-signed certificates, so the certificate proves nothing here.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        try:
            connection.settimeout(self._remaining())
            return context.wrap_socket(connection, server_hostname=self._parts.hostname)
        except BaseException:
            connection.close()
            raise

    def _remaining(self) -> float:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def _request(self, connection: socket.socket, login: str | None = None) -> tuple[int, str]:
        self._sequence += 1
        lines = [
            f"DESCRIBE {self._url} RTSP/1.0",
            f"CSeq: {self._sequence}",
            "Accept: application/sdp",
            "User-Agent: Nightglass",
        ]
        if login:
            lines.append(f"Authorization: {login}")
        connection.settimeout(self._remaining())
        connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        return self._read_response(connection)

    def _read_response(self, connection: socket.socket) -> tuple[int, str]:
        data = b""
        while b"\r\n\r\n" not in data:
            data += self._receive(connection)
            if len(data) > MAX_RESPONSE:
                raise _Offline("The answer is not RTSP.")
        head, _, body = data.partition(b"\r\n\r\n")
        headers = head.decode("utf-8", "replace")
        status = re.match(r"RTSP/\d\.\d (\d{3})", headers)
        if not status:
            raise _Offline("The answer is not RTSP.")
        # Read the body too, so that a second request starts on a clean connection.
        length = re.search(r"^Content-Length:\s*(\d{1,6})\s*$", headers, re.I | re.M)
        missing = min(int(length[1]), MAX_RESPONSE) - len(body) if length else 0
        while missing > 0:
            missing -= len(self._receive(connection))
        return int(status[1]), headers

    def _receive(self, connection: socket.socket) -> bytes:
        connection.settimeout(self._remaining())
        data = connection.recv(4096)
        if not data:
            raise ConnectionError
        return data

    def _login(self, headers: str) -> str:
        user = unquote(self._parts.username or "")
        password = unquote(self._parts.password or "")
        challenges = re.findall(r"^WWW-Authenticate:\s*(\w+)\s*(.*?)\s*$", headers, re.I | re.M)
        # Prefer Digest: it does not send the password itself.
        for scheme, text in challenges:
            if scheme.lower() == "digest" and (login := self._digest(user, password, text)):
                return login
        if any(scheme.lower() == "basic" for scheme, _ in challenges):
            return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        raise _Offline("The camera asks for a login method that is not supported.")

    def _digest(self, user: str, password: str, challenge: str) -> str | None:
        fields = {
            name.lower(): quoted or plain
            for name, quoted, plain in re.findall(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))', challenge)
        }
        algorithm = fields.get("algorithm", "MD5")
        hashes = {"MD5": hashlib.md5, "SHA-256": hashlib.sha256}
        qops = [qop.strip() for qop in fields.get("qop", "").split(",")]
        if algorithm.upper() not in hashes or (fields.get("qop") and "auth" not in qops):
            return None

        def h(text: str) -> str:
            return hashes[algorithm.upper()](text.encode()).hexdigest()

        realm, nonce = fields.get("realm", ""), fields.get("nonce", "")
        a1, a2 = h(f"{user}:{realm}:{password}"), h(f"DESCRIBE:{self._url}")
        answer = {"username": user, "realm": realm, "nonce": nonce, "uri": self._url}
        extra = ""
        if fields.get("qop"):
            cnonce = secrets.token_hex(8)
            answer |= {"cnonce": cnonce, "response": h(f"{a1}:{nonce}:00000001:{cnonce}:auth:{a2}")}
            extra = ", qop=auth, nc=00000001"
        else:
            answer["response"] = h(f"{a1}:{nonce}:{a2}")
        if "opaque" in fields:
            answer["opaque"] = fields["opaque"]
        if "algorithm" in fields:
            extra += f", algorithm={algorithm}"
        # A quote or line break in the user name must not end the header field.
        if any(re.search(r'["\\\r\n]', value) for value in answer.values()):
            raise _Offline("The user name contains a character that cannot be sent.")
        return "Digest " + ", ".join(f'{k}="{v}"' for k, v in answer.items()) + extra
