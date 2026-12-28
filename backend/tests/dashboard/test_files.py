"""What can be checked about the dashboard without a browser. The logic has tests in *.test.js."""

import json
import re
import threading
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.api.dashboard import FILES
from app.core.config import Settings
from app.main import create_app
from tests.dashboard.mock_server import serve

SOURCES = {
    path: path.read_text("utf-8")
    for path in FILES.rglob("*")
    if path.is_file() and path.suffix not in (".woff2", ".jpg") and path.name != "OFL.txt"
}
SCRIPTS = {path: text for path, text in SOURCES.items() if path.suffix == ".js"}


def test_text_never_becomes_html_or_code() -> None:
    forbidden = r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|\beval\(|srcdoc"
    for path, text in SCRIPTS.items():
        assert not re.search(forbidden, text), path


def test_the_page_works_with_a_strict_policy() -> None:
    page = SOURCES[FILES / "index.html"]
    assert not re.search(r"<style|\sstyle=|\son[a-z]+=|javascript:", page)
    assert re.findall(r"<script(.*?)>(.*?)</script>", page) == [
        (' type="module" src="js/start.js"', "")
    ]


def test_nothing_comes_from_other_sites() -> None:
    for path, text in SOURCES.items():
        addresses = set(re.findall(r"(?:https?:)?//[\w-]+\.[\w.-]+", text))
        assert addresses <= {"http://www.w3.org"}, path  # the name space of SVG


def test_every_javascript_test_runs_in_the_browser_too() -> None:
    folder = Path(__file__).parent
    page = (folder / "run.html").read_text("utf-8")
    for path in folder.glob("*.test.js"):
        assert f'"{path.name.removesuffix(".test.js")}"' in page


def test_every_import_exists() -> None:
    for path, text in SCRIPTS.items():
        for name in re.findall(r'from "(\.[^"]+)"', text):
            assert (path.parent / name).resolve() in SCRIPTS, f"{path}: {name}"


def test_fonts_are_shipped_with_their_licence() -> None:
    style = FILES / "css" / "app.css"
    fonts = re.findall(r'url\("([^"]+\.woff2)"\)', SOURCES[style])
    assert len(fonts) == 4
    for name in fonts:
        assert (style.parent / name).read_bytes().startswith(b"wOF2")
    assert "SIL OPEN FONT LICENSE" in (FILES / "fonts" / "OFL.txt").read_text("utf-8")


def test_the_api_has_every_route_the_page_uses() -> None:
    settings = Settings(database_url="postgresql://nobody@nowhere/nothing")
    routes = {
        (method.upper(), re.sub(r"\{\w+\}", "{id}", path))
        for path, methods in create_app(settings).openapi()["paths"].items()
        for method in methods
    }
    script = SCRIPTS[FILES / "js" / "api.js"]
    used = {
        (method, "/api/v1" + path.replace("${id}", "{id}"))
        for method, path in re.findall(r'call\("([A-Z]+)", ["`]([^"`]+)["`]', script)
    }
    used |= {("GET", f"/api/v1{path}") for path in re.findall(r'\ball\("([^"]+)"', script)}
    used |= {("GET", path) for path in re.findall(r'request\("GET", "([^"]+)"', script)}
    assert len(used) > 20
    assert used <= routes


@pytest.fixture
def mock() -> Iterator[str]:
    servers = serve(0)
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{servers[0].server_address[1]}"
    for server in servers:
        server.shutdown()
        server.server_close()


def test_the_mock_server_answers(mock: str) -> None:
    """Its answers go through the real schemas, so a changed field breaks this."""

    def get(path: str) -> object:
        with urllib.request.urlopen(mock + path) as response:
            return json.load(response)

    for path in ("cameras", "models", "pipelines", "pipelines/6/metrics", "session", "tokens"):
        assert get(f"/api/v1/{path}")
    assert get("/api/v1/pipelines/6/detections/latest") == []

    # The two answers that the page asks for with a body.
    def send(method: str, path: str, body: object) -> object:
        data = json.dumps(body).encode()
        request = urllib.request.Request(f"{mock}/api/v1/{path}", data, method=method)
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    found = send("POST", "models/check", {"triton_model_name": "yolox_s"})
    assert isinstance(found, dict)
    assert (found["model_classes"], found["matches"]) == (80, True)
    send("POST", "pipelines/6/start", {})
    deadline = time.monotonic() + 10
    while not get("/api/v1/pipelines/6/detections/latest") and time.monotonic() < deadline:
        time.sleep(0.1)
    follow = {"camera_id": 1, "track_id": 5}
    shown = {"min_score": 0.5, "follow": follow}
    assert send("PUT", "pipelines/6/display", {"follow": follow}) == shown
