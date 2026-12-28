"""What needs a login, and what the browser is told. No database is used here."""

import contextlib
import logging
import re
import time
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import login as gate
from app.api.dashboard import FILES
from app.api.login import PLAIN_COOKIE, SECURE_COOKIE
from app.core.config import Settings
from app.core.errors import TooMany
from app.core.logging import _clean, configure_logging
from app.core.passwords import hash_password, is_old, is_password, weakness
from app.main import create_app
from app.services.login import Credential
from app.services.login import logger as login_logger
from tests.fakes import FakeLogin
from tests.helpers import API, AUTH, BASE_URL, REPORTS, error_code

NO_DATABASE = "postgresql://nobody@127.0.0.1:1/nothing"
OWN_PAGE = {"Origin": BASE_URL}
OPEN = {
    ("GET", "/health"),
    ("GET", "/health/live"),
    ("GET", f"{API}/session"),
    ("POST", f"{API}/session"),
    ("POST", f"{API}/setup"),
}


@pytest.fixture
def login() -> FakeLogin:
    return FakeLogin()


@pytest.fixture
def app(login: FakeLogin) -> FastAPI:
    return create_app(Settings(database_url=NO_DATABASE, api_docs=True), checks_login=login)


@pytest.fixture
def stranger(app: FastAPI) -> TestClient:
    return TestClient(app, base_url=BASE_URL)


def bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def cookie(secret: str, name: str = PLAIN_COOKIE) -> dict[str, str]:
    return {"Cookie": f"{name}={secret}"}


# ---- Closed unless opened


def all_routes(app: FastAPI) -> set[tuple[str, str]]:
    listed = {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    preview = {
        ("POST", "/preview/{id}/whep"),
        ("PATCH", "/preview/{id}/whep/{name}"),
        ("DELETE", "/preview/{id}/whep/{name}"),
        ("GET", "/preview/{id}/{file}"),
    }
    return listed | preview | {("GET", "/metrics"), ("GET", "/openapi.json")}


def test_every_route_needs_a_login(app: FastAPI, stranger: TestClient) -> None:
    routes = {route for route in all_routes(app) if not route[1].startswith("/internal/")}
    assert len(routes) > 40
    assert routes > OPEN
    for method, path in routes - OPEN:
        address = re.sub(r"\{\w+\}", "1", path)
        for sent in ({}, bearer("wrong"), cookie("wrong"), {"Authorization": "Basic dGVzdA=="}):
            answer = stranger.request(method, address, headers={**OWN_PAGE, **sent})
            assert error_code(answer, 401) == "login_required", (method, path, sent)


@pytest.mark.parametrize(("chosen", "status"), [({}, 404), ({"api_docs": True}, 200)])
def test_the_page_with_a_foreign_script_is_off_unless_chosen(
    login: FakeLogin, chosen: dict[str, bool], status: int
) -> None:
    app = create_app(Settings(database_url=NO_DATABASE, **chosen), checks_login=login)
    client = TestClient(app, base_url=BASE_URL, headers=AUTH)
    assert client.get("/docs").status_code == status
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize(
    "path", ["/nothing", "/js", "/healthy", "/api/v1/session/", "/js/../metrics"]
)
def test_unknown_addresses_are_closed_too(stranger: TestClient, path: str) -> None:
    request = httpx.Request("GET", f"{BASE_URL}{path}")
    request.url = httpx.URL(BASE_URL).copy_with(raw_path=path.encode())
    assert stranger.send(request).status_code in (401, 404)


def test_an_address_with_control_characters_does_not_exist(stranger: TestClient) -> None:
    for path in ("/api/v1/tokens/1%0A", "/api/v1/tokens%0A", "/api/v1/session%0D", "/%7F"):
        answer = stranger.delete(path, headers=bearer("control"))
        assert answer.status_code == 404, path


def test_half_a_character_is_no_password(stranger: TestClient) -> None:
    headers = {"Origin": BASE_URL, "Content-Type": "application/json"}
    for body in (r'{"name": "a", "password": "\ud800x"}', r'{"name": "\ud800", "password": "x"}'):
        answer = stranger.post("/api/v1/session", content=body.encode(), headers=headers)
        assert error_code(answer, 422) == "validation_error"


def test_the_setup_code_is_shown_at_every_level(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("ERROR")
    login_logger.info("shown")
    logging.getLogger("app.main").warning("hidden")
    seen = capsys.readouterr().out
    assert "shown" in seen
    assert "hidden" not in seen


def test_the_page_itself_is_open(stranger: TestClient) -> None:
    for path in ("/", "/index.html", "/js/app.js", "/css/app.css", "/icon.svg", "/health/live"):
        assert stranger.get(path).status_code == 200, path
    assert "version" not in stranger.get("/health").json()
    assert stranger.post("/js/app.js", headers=OWN_PAGE).status_code == 401


def test_every_file_of_the_page_is_open(stranger: TestClient) -> None:
    # The login page needs its picture and fonts too, not only the scripts.
    folders = {path.name for path in FILES.iterdir() if path.is_dir()}
    assert {"css", "fonts", "img", "js"} <= folders
    for folder in folders:
        file = next(path for path in (FILES / folder).rglob("*") if path.is_file())
        path = f"/{file.relative_to(FILES).as_posix()}"
        assert stranger.get(path).status_code == 200, path


def test_before_the_setup_it_says_so(stranger: TestClient, login: FakeLogin) -> None:
    login.has_account = False
    assert error_code(stranger.get(f"{API}/cameras"), 401) == "setup_required"


def test_the_runtime_needs_no_login_on_its_own_port(stranger: TestClient) -> None:
    assert stranger.post(REPORTS, json={}).status_code == 422
    assert stranger.post("/internal/runtime/reports", json={}).status_code == 404


def test_strangers_cannot_send_much(stranger: TestClient) -> None:
    answer = stranger.post(f"{API}/session", content=b"x" * 20_000, headers=OWN_PAGE)
    assert error_code(answer, 413) == "request_too_large"
    parts = iter([b"x"])  # its length is not announced
    assert stranger.post(f"{API}/session", content=parts, headers=OWN_PAGE).status_code == 413


# ---- What a login may do


@pytest.mark.parametrize("name", [PLAIN_COOKIE, SECURE_COOKIE])
def test_a_cookie_only_counts_for_the_own_page(stranger: TestClient, name: str) -> None:
    sent = cookie("test", name)
    assert stranger.get("/openapi.json", headers=sent).status_code == 200
    address = f"{API}/no-such-thing"
    assert error_code(stranger.post(address, headers=sent), 403) == "origin_required"
    for site in ("cross-site", "same-site", "none"):
        answer = stranger.post(address, headers={**sent, "Sec-Fetch-Site": site})
        assert error_code(answer, 403) == "origin_required"
    other_port = {**sent, "Origin": "http://localhost:3000"}
    assert error_code(stranger.post(address, headers=other_port), 403) == "origin_not_allowed"
    for page in (OWN_PAGE, {"Sec-Fetch-Site": "same-origin"}):
        assert stranger.post(address, headers={**sent, **page}).status_code == 404


def test_a_wrong_token_is_not_saved_by_a_cookie(stranger: TestClient) -> None:
    sent = {**cookie("test"), **bearer("wrong"), **OWN_PAGE}
    assert error_code(stranger.get("/openapi.json", headers=sent), 401) == "login_required"


def test_what_tokens_may_do(stranger: TestClient) -> None:
    address = f"{API}/no-such-thing"
    for secret in ("read", "control"):
        assert stranger.get("/openapi.json", headers=bearer(secret)).status_code == 200
        for path in ("session", "account/password", "tokens", "tokens/1"):
            for method in ("DELETE", "PUT"):
                answer = stranger.request(method, f"{API}/{path}", headers=bearer(secret))
                assert error_code(answer, 403) == "login_required"
        assert stranger.get(f"{API}/tokens", headers=bearer(secret)).status_code == 403
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        answer = stranger.request(method, address, headers=bearer("read"))
        assert error_code(answer, 403) == "read_only_token"
        assert stranger.request(method, address, headers=bearer("control")).status_code == 404


def test_passwords_are_only_taken_where_nobody_reads_along(stranger: TestClient) -> None:
    data = {"name": "me", "password": "a password that is long"}
    for address, status in (
        ("http://localhost:8000", 503),  # goes on, to a database that is not there
        ("http://127.0.0.1", 503),
        ("http://backend", 403),
    ):
        answer = stranger.post(f"{address}{API}/session", json=data, headers={"Origin": address})
        assert answer.status_code == status, address
    assert answer.json()["error"]["code"] == "https_required"
    behind_a_proxy = {"Origin": "https://backend"}
    answer = stranger.post(f"http://backend{API}/session", json=data, headers=behind_a_proxy)
    assert answer.status_code == 503


# ---- Connections that stay open


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "CHECK_SECONDS", 0.05)


@pytest.fixture
def sockets(login: FakeLogin, quick: None) -> Iterator[TestClient]:
    from fastapi import WebSocket

    inner = FastAPI()

    @inner.websocket("/ws/echo")
    async def echo(socket: WebSocket) -> None:
        await socket.accept()
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                await socket.send_text(await socket.receive_text())

    inner.add_middleware(gate.LoginMiddleware, login=login)
    with TestClient(inner, base_url=BASE_URL) as client:
        yield client


def closed_with(client: TestClient, headers: dict[str, str]) -> int:
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect("/ws/echo", headers=headers) as socket,
    ):
        socket.receive_text()
    return closed.value.code


def test_a_websocket_needs_a_login_and_the_own_page(sockets: TestClient) -> None:
    assert closed_with(sockets, OWN_PAGE) == gate.ENDED
    assert closed_with(sockets, bearer("wrong")) == gate.ENDED
    assert closed_with(sockets, cookie("test")) == 1008
    for sent in (bearer("read"), {**cookie("test"), **OWN_PAGE}):
        with sockets.websocket_connect("/ws/echo", headers=sent) as socket:
            socket.send_text("a")
            assert socket.receive_text() == "a"


def test_a_websocket_ends_with_its_login(sockets: TestClient, login: FakeLogin) -> None:
    with sockets.websocket_connect("/ws/echo", headers=bearer("read")) as socket:
        time.sleep(0.2)
        socket.send_text("still there")
        assert socket.receive_text() == "still there"
        login.ended.add(Credential.of("token", "read"))
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_text()
    assert closed.value.code == gate.ENDED


# ---- Passwords


def test_a_password_is_stored_so_that_it_can_only_be_checked() -> None:
    stored = hash_password("süß und lang genug 🔑")
    assert "lang" not in stored
    assert stored != hash_password("süß und lang genug 🔑")
    assert is_password("süß und lang genug 🔑", stored)
    assert not is_password("süß und lang genug", stored)
    assert not is_old(stored)
    weak = stored.replace("$131072$", "$16384$")
    assert is_old(weak)
    assert not is_password("süß und lang genug 🔑", weak)


def test_not_more_than_two_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from app.core import passwords

    full = threading.BoundedSemaphore(1)
    full.acquire()
    monkeypatch.setattr(passwords, "_AT_ONCE", full)
    monkeypatch.setattr(passwords, "_WAIT_SECONDS", 0.01)
    with pytest.raises(TooMany) as error:
        hash_password("a password that is long")
    assert error.value.headers == {"Retry-After": "2"}


@pytest.mark.parametrize(
    "password",
    [
        "aaaaaaaaaaaaaaaa",
        "abababababababab",
        "passwordpassword",
        "Password12345678",
        "123456789012345678",
        "abcdefghijklmnopq",
        "zyxwvutsrqponmlk",
        "qwertyuiopasdfgh",
        "corevision corevision",
        "CoreVision-2026",
        "zakariae zakariae 1",
    ],
)
def test_easy_passwords_are_refused(password: str) -> None:
    assert weakness(password, "Zakariae"), password


@pytest.mark.parametrize(
    "password",
    [
        "four plain small words",
        "J7#kd02ns!!xQpz",
        "le chat dort sur la table",
        "Tr0ub4dor and three",
    ],
)
def test_others_are_taken(password: str) -> None:
    assert weakness(password, "admin") is None


def test_tokens_are_hidden_in_logs() -> None:
    assert _clean("sent cv_" + "aB3-_" * 8 + " twice") == "sent cv_*** twice"
    assert _clean("sent ng_" + "aB3-_" * 8 + " twice") == "sent ng_*** twice"


def test_the_database_that_is_away_is_not_a_missing_login(app: FastAPI) -> None:
    settings = Settings(database_url="postgresql://nobody@127.0.0.1:1/nothing")
    client = TestClient(create_app(settings), base_url=BASE_URL)
    for sent in (AUTH, cookie("test"), {}):
        answer = client.get(f"{API}/cameras", headers=sent)
        assert error_code(answer, 503) == "database_unavailable"
