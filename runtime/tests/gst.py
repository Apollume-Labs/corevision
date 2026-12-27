"""GStreamer for tests that want the real thing, without a GPU. Skips them where it is missing."""

import contextlib
import threading
import time
from collections.abc import Callable

import pytest

from tests.conftest import free_port

with contextlib.suppress(ImportError):  # the packages from PyPI have to be set up first
    import gstreamer_libs

    gstreamer_libs.setup_python_environment()
gi = pytest.importorskip("gi", reason="needs GStreamer")
try:
    for name in ("Gst", "GstApp", "GstRtspServer"):
        gi.require_version(name, "1.0")
except ValueError as e:
    pytest.skip(str(e), allow_module_level=True)

from gi.repository import GLib, Gst, GstApp, GstRtspServer  # noqa: E402, F401

__all__ = ["GLib", "Gst", "Server", "until"]
Gst.init(None)


def until(condition: Callable[[], object], seconds: float = 15) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


class Server:
    """A camera: serves GStreamer launch lines over RTSP."""

    def __init__(self) -> None:
        self.context = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.context, False)
        self.port = free_port()
        self.server = GstRtspServer.RTSPServer.new()
        self.server.set_address("127.0.0.1")
        self.server.set_service(str(self.port))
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
        return f"rtsp://127.0.0.1:{self.port}/{path}"

    def serve(self, path: str, launch: str) -> None:
        factory = GstRtspServer.RTSPMediaFactory.new()
        factory.set_launch(f"( {launch} )")
        self.server.get_mount_points().add_factory(f"/{path}", factory)
