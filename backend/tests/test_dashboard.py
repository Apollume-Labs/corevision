from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.dashboard import Dashboard
from app.core.config import Settings
from tests.helpers import API, AUTH, BASE_URL, error_code, make_app


@pytest.fixture
def page(settings: Settings, tmp_path: Path) -> TestClient:
    (tmp_path / "index.html").write_text("<title>CoreVision</title>")
    (tmp_path / "app.js").write_text("export {}")
    app = make_app(settings)
    app.router.routes[-1] = Dashboard(tmp_path)
    return TestClient(app, base_url=BASE_URL, headers=AUTH)


def test_the_page_and_its_headers(page: TestClient) -> None:
    response = page.get("/")
    assert "CoreVision" in response.text
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "unsafe" not in policy
    assert "connect-src 'self';" in policy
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
    slash = page.get(f"{API}/cameras/", follow_redirects=False)
    assert slash.status_code == 307
