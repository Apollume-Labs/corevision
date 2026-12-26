from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.dashboard import Dashboard
from app.core.config import Settings
from app.main import create_app
from tests.helpers import API, BASE_URL, error_code


@pytest.fixture
def page(settings: Settings, tmp_path: Path) -> TestClient:
    (tmp_path / "index.html").write_text("<title>Nightglass</title>")
    (tmp_path / "app.js").write_text("export {}")
    custom = settings.model_copy(update={"preview_hls_url": "https://video.example:8443/x"})
    app: FastAPI = create_app(Settings.model_validate(custom.model_dump()))
    app.router.routes[-1] = Dashboard(custom_settings(app), tmp_path)
    return TestClient(app, base_url=BASE_URL)


def custom_settings(app: FastAPI) -> Settings:
    settings = app.state.services.settings
    assert isinstance(settings, Settings)
    return settings


def test_the_page_and_its_headers(page: TestClient) -> None:
    response = page.get("/")
    assert "Nightglass" in response.text
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "unsafe" not in policy
    assert "connect-src 'self' http://127.0.0.1:8889 https://video.example:8443;" in policy
    assert response.headers["Cache-Control"] == "no-cache"
    script = page.get("/app.js")
    assert "javascript" in script.headers["Content-Type"]
    # A browser that has the file gets a short answer.
    again = page.get("/app.js", headers={"If-None-Match": script.headers["ETag"]})
    assert (again.status_code, again.headers["Cache-Control"]) == (304, "no-cache")


def test_the_api_answers_as_without_a_page(page: TestClient) -> None:
    assert page.get("/health/live").json() == {"status": "alive"}
    assert "Content-Security-Policy" not in page.get("/health/live").headers
    assert error_code(page.get(f"{API}/nothing"), 404) == "not_found"
    assert error_code(page.post("/nothing"), 404) == "not_found"
    assert error_code(page.put(f"{API}/cameras"), 405) == "method_not_allowed"
    assert error_code(page.get("/nothing.js"), 404) == "not_found"
    assert error_code(page.get("/..%2fmain.py"), 404) == "not_found"
    slash = page.get(f"{API}/config/", follow_redirects=False)
    assert slash.status_code == 307


def test_config(page: TestClient) -> None:
    assert page.get(f"{API}/config").json() == {
        "webrtc_url": "http://127.0.0.1:8889",
        "hls_url": "https://video.example:8443/x",
    }
