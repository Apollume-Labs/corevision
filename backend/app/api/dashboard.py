"""The web page at /, from the files in app/dashboard, and the settings it needs."""

from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field, HttpUrl
from starlette.datastructures import MutableHeaders
from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.types import Message, Receive, Scope, Send

from app.api.deps import ServicesDep
from app.core.config import Settings

FILES = Path(__file__).parent.parent / "dashboard"
NOT_FILES = ("/api/", "/ws/", "/health/")

router = APIRouter(prefix="/api/v1/config", tags=["dashboard"])


class DashboardConfig(BaseModel):
    webrtc_url: str = Field(description="A preview is at {webrtc_url}/live/{output_rtsp_port}/whep")
    hls_url: str = Field(description="... and at {hls_url}/live/{output_rtsp_port}/index.m3u8")


@router.get("")
async def dashboard_config(services: ServicesDep) -> DashboardConfig:
    settings = services.settings
    return DashboardConfig(
        webrtc_url=str(settings.preview_webrtc_url).rstrip("/"),
        hls_url=str(settings.preview_hls_url).rstrip("/"),
    )


class Dashboard(Mount):
    """Comes last, and only takes what can be a file, so that the API answers as without it."""

    def __init__(self, settings: Settings, files: Path = FILES, path: str = "/") -> None:
        self._files = StaticFiles(directory=files, html=True, check_dir=False)
        self._headers = {
            "Content-Security-Policy": _policy(settings),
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


def _policy(settings: Settings) -> str:
    previews = f"{_origin(settings.preview_webrtc_url)} {_origin(settings.preview_hls_url)}"
    return "; ".join(
        (
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self'",
            "img-src 'self' data:",
            "font-src 'self'",
            f"connect-src 'self' {previews}",
            f"media-src 'self' blob: {previews}",
            "manifest-src 'self'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )


def _origin(url: HttpUrl) -> str:
    return f"{url.scheme}://{url.host}:{url.port}"
