"""GStreamer for tests that want the real thing, without a GPU. Skips them where it is missing."""

import contextlib
import shutil
import socket
import socketserver
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.conftest import PASSWORD, free_port

with contextlib.suppress(ImportError):  # the packages from PyPI have to be set up first
    import gstreamer_libs

    gstreamer_libs.setup_python_environment()
gi = pytest.importorskip("gi", reason="needs GStreamer")
try:
    for name in ("Gst", "GstApp", "GstRtsp", "GstRtspServer"):
        gi.require_version(name, "1.0")
except ValueError as e:
    pytest.skip(str(e), allow_module_level=True)

from gi.repository import Gio, GLib, Gst, GstApp, GstRtsp, GstRtspServer  # noqa: E402, F401

__all__ = ["GLib", "Gst", "Server", "until"]
Gst.init(None)


def until(condition: Callable[[], object], seconds: float = 15) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


def own_certificate(folder: Path) -> str:
    """A self-signed certificate and its key, as cameras make them."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("needs openssl")
    key, certificate = folder / "key.pem", folder / "certificate.pem"
    wanted = ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=cam"]
    files = ["-keyout", str(key), "-out", str(certificate)]
    subprocess.run([openssl, *wanted, *files], check=True, capture_output=True)
    return certificate.read_text() + key.read_text()


class Server:
    """A camera: serves GStreamer launch lines over RTSP, or RTSPS with a certificate.

    With `login`, basic or digest, it asks for the user `user` and PASSWORD.
    """

    def __init__(self, certificate: str | None = None, login: str | None = None) -> None:
        self.context = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.context, False)
        self.port = free_port()
        self.server = GstRtspServer.RTSPServer.new()
        self.server.set_address("127.0.0.1")
        self.server.set_service(str(self.port))
        self.scheme = "rtsps" if certificate else "rtsp"
        self.user = f"user:{PASSWORD}@" if login else ""
        if certificate or login:
            auth = GstRtspServer.RTSPAuth.new()
            # Without a role nobody may watch.
            viewer = GstRtspServer.RTSPToken.new()
            viewer.set_string("media.factory.role", "viewer")
            if certificate:
                auth.set_tls_certificate(Gio.TlsCertificate.new_from_pem(certificate, -1))
            if login == "digest":
                auth.set_supported_methods(GstRtsp.RTSPAuthMethod.DIGEST)
                auth.add_digest("user", PASSWORD, viewer)
            elif login == "basic":
                basic = GstRtspServer.RTSPAuth.make_basic("user", PASSWORD)
                auth.add_basic(basic, viewer)
            else:
                auth.set_default_token(viewer)
            self.server.set_auth(auth)
        self.source = self.server.attach(self.context)
        self.thread = threading.Thread(target=self.loop.run, daemon=True)
        self.thread.start()

    def close(self) -> None:
        """Ends its threads too: GStreamer crashes when Python shuts down while they still work."""
        assert until(lambda: not self.server.client_filter(None)), "a camera reader still runs"
        self.context.find_source_by_id(self.source).destroy()
        self.loop.quit()
        self.thread.join(5)
        assert not self.thread.is_alive()
        GstRtspServer.RTSPThreadPool.cleanup()

    def url(self, path: str) -> str:
        return f"{self.scheme}://{self.user}127.0.0.1:{self.port}/{path}"

    def serve(self, path: str, launch: str) -> None:
        factory = GstRtspServer.RTSPMediaFactory.new()
        factory.set_launch(f"( {launch} )")
        if self.server.get_auth():
            permissions = GstRtspServer.RTSPPermissions.new()
            for right in ("media.factory.access", "media.factory.construct"):
                permissions.add_permission_for_role("viewer", right, True)
            factory.set_permissions(permissions)
        self.server.get_mount_points().add_factory(f"/{path}", factory)


@contextlib.contextmanager
def other_controls(server: Server, session: str, media: str) -> Iterator[str]:
    """The same camera, with these control addresses in its description. Gives its host and port."""

    def own(control: str) -> bytes:
        port = between.server_address[1]
        return f"a=control:{control.format(address=f'127.0.0.1:{port}')}".encode()

    def description(data: bytes) -> bytes:
        head, _, body = data.partition(b"\r\n\r\n")
        body = body.replace(b"a=control:*", own(session))
        body = body.replace(b"a=control:stream=0", own(media))
        lines = [line for line in head.split(b"\r\n") if not line.startswith(b"Content-Length")]
        return b"\r\n".join([*lines, b"Content-Length: %d" % len(body), b"", body])

    class Between(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            with socket.create_connection(("127.0.0.1", server.port)) as camera:
                back = threading.Thread(target=self.answers, args=(camera,), daemon=True)
                back.start()
                with contextlib.suppress(OSError):
                    while data := self.request.recv(65536):
                        camera.sendall(data)
                    camera.shutdown(socket.SHUT_RDWR)
                back.join(5)

        def answers(self, camera: socket.socket) -> None:
            with contextlib.suppress(OSError):
                while data := camera.recv(65536):
                    if b"a=control:*" in data:
                        data = description(data)
                    self.request.sendall(data)

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Between) as between:
        between.daemon_threads = True
        threading.Thread(target=between.serve_forever, daemon=True).start()
        try:
            yield f"127.0.0.1:{between.server_address[1]}"
        finally:
            between.shutdown()
