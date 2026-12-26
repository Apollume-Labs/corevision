"""Ask a camera over RTSP whether its stream can be opened."""

import base64
import hashlib
import re
import secrets
import socket
import ssl
import time
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Address, IPv6Network, ip_address
from typing import Protocol
from urllib.parse import SplitResult, unquote, urlsplit

from app.core.errors import Invalid
from app.models.camera import CameraStatus

DEFAULT_PORTS = {"rtsp": 554, "rtsps": 322}
MAX_RESPONSE = 64 * 1024


@dataclass(frozen=True)
class CheckResult:
    status: CameraStatus
    reason: str | None = None


class CameraChecker(Protocol):
    def check(self, url: str) -> CheckResult:
        """Raises Invalid when the address is outside the allowed networks."""


class _Offline(Exception):
    pass


class RtspCameraChecker:
    def __init__(self, timeout: float, allowed: tuple[IPv4Network | IPv6Network, ...]) -> None:
        self._timeout = timeout
        self._allowed = allowed

    def check(self, url: str) -> CheckResult:
        parts = urlsplit(url)
        try:
            address = self._resolve(parts)
            _Conversation(parts, address, time.monotonic() + self._timeout).describe()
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

    def _resolve(self, parts: SplitResult) -> tuple[str, int]:
        """Look the name up once and connect to that address, so it cannot change in between."""
        port = parts.port or DEFAULT_PORTS[parts.scheme]
        try:
            found = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise _Offline("The host name could not be found.") from None
        for *_, sockaddr in found:
            address = ip_address(sockaddr[0])
            if isinstance(address, IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if any(address in network for network in self._allowed):
                return str(address), port
        raise Invalid(
            "camera_address_not_allowed",
            "This address is outside the networks allowed by CAMERA_ALLOWED_NETWORKS.",
        )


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
