"""The web page at /, from the files in app/dashboard."""

from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.types import Message, Receive, Scope, Send

FILES = Path(__file__).parent.parent / "dashboard"
NOT_FILES = ("/api/", "/ws/", "/health/", "/preview/")
_POLICY = "; ".join(
    (
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "media-src 'self' blob:",
        "manifest-src 'self'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)


class Dashboard(Mount):
    """Comes last, and only takes what can be a file, so that the API answers as without it."""

    def __init__(self, files: Path = FILES, path: str = "/") -> None:
        self._files = StaticFiles(directory=files, html=True, check_dir=False)
        self._headers = {
            "Content-Security-Policy": _POLICY,
            # Browsers ask each time whether a file changed, so an update is seen at once.
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        super().__init__(path, app=self._serve, name="dashboard")

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if (
            scope["type"] != "http"
            or scope["method"] not in ("GET", "HEAD")
            or scope["path"].startswith(NOT_FILES)
        ):
            return Match.NONE, {}
        return super().matches(scope)

    async def _serve(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(self._headers)
            await send(message)

        await self._files(scope, receive, send_with_headers)
