"""The live picture through the backend, with a made-up MediaMTX."""

import asyncio
import gc
import time
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import preview
from app.core.config import Settings
from app.main import create_app
from app.services.login import Credential
from tests.fakes import FakeLogin
from tests.helpers import BASE_URL, error_code

SECRET = "4c0f0f64-6a1b-4a43-8d8b-0a4f1f1c0001"
READ = {"Authorization": "Bearer read"}
OFFER = {**READ, "Content-Type": "application/sdp"}


class Media:
    """Answers as MediaMTX does, and remembers what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []
        self.sent: list[httpx.Request] = []
        self.location = f"/live/8601/whep/{SECRET}"
        self.is_up = True
        self.gone: set[str] = set()  # connections whose browser has left

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not self.is_up:
            raise httpx.ConnectError("away")
        self.sent.append(request)
        self.asked.append((request.method, str(request.url)))
        if request.method == "POST":
            kind = {"Location": self.location, "Content-Type": "application/sdp"}
            return httpx.Response(201, content=b"answer", headers=kind)
        if request.method == "GET":
            kind = {"Content-Type": "application/vnd.apple.mpegurl", "Set-Cookie": "a=b"}
            return httpx.Response(200, content=b"#EXTM3U", headers=kind)
        if request.url.path.rpartition("/")[2] in self.gone:
            return httpx.Response(404)
        # Like MediaMTX, which checks this before it looks for the connection.
        fragment = "application/trickle-ice-sdpfrag"
        if request.method == "PATCH" and request.headers["Content-Type"] != fragment:
            return httpx.Response(400)
        return httpx.Response(200 if request.method == "DELETE" else 204)


@pytest.fixture
def media() -> Media:
    return Media()


@pytest.fixture
def login() -> FakeLogin:
    return FakeLogin()


@pytest.fixture
def viewer(media: Media, login: FakeLogin, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(preview, "CHECK_SECONDS", 0.05)
    monkeypatch.setattr(preview, "_port", lambda _, pipeline_id: 8600 + pipeline_id)
    settings = Settings(database_url="postgresql://nobody@127.0.0.1:1/nothing")
    app = create_app(settings, checks_login=login)
    previews, transport = previews_of(app), httpx.MockTransport(media)
    for client_, name in ((previews.http, "http"), (previews.ending_http, "ending_http")):
        jar = client_.cookies.jar
        setattr(previews, name, httpx.AsyncClient(transport=transport, cookies=jar))
    with TestClient(app, base_url=BASE_URL) as client:
        yield client


def previews_of(app: Any) -> preview.Previews:
    assert isinstance(app, FastAPI)
    found = app.state.services.previews
    assert isinstance(found, preview.Previews)
    return found


INSIDE = "http://media:8889/live/8601/whep"


def test_a_connection_from_offer_to_end(viewer: TestClient, media: Media) -> None:
    answer = viewer.post("/preview/1/whep", content=b"offer", headers=OFFER)
    assert (answer.status_code, answer.content) == (201, b"answer")
    assert answer.headers["Location"] == f"/preview/1/whep/{SECRET}"
    assert answer.headers["Content-Type"] == "application/sdp"
    sent = media.sent[0]
    assert (sent.content, sent.headers["Content-Type"]) == (b"offer", "application/sdp")
    assert "Authorization" not in sent.headers
    fragment = READ | {"Content-Type": "application/trickle-ice-sdpfrag"}
    more = viewer.patch(answer.headers["Location"], content=b"more", headers=fragment)
    assert more.status_code == 204
    # The same connection below another pipeline does not exist.
    assert viewer.delete(f"/preview/2/whep/{SECRET}", headers=READ).status_code == 404
    assert viewer.delete(answer.headers["Location"], headers=READ).status_code == 204
    assert viewer.delete(answer.headers["Location"], headers=READ).status_code == 404
    assert media.asked == [
        ("POST", INSIDE),
        ("PATCH", f"{INSIDE}/{SECRET}"),
        ("DELETE", f"{INSIDE}/{SECRET}"),
    ]


def test_a_connection_ends_with_its_login(
    viewer: TestClient, media: Media, login: FakeLogin
) -> None:
    viewer.post("/preview/1/whep", content=b"offer", headers=OFFER)
    time.sleep(0.2)
    assert len(media.asked) == 1
    media.is_up = False
    login.ended.add(Credential.of("token", "read"))
    time.sleep(0.2)
    media.is_up = True  # it is tried until it works
    end = time.monotonic() + 5
    while len(media.asked) < 2 and time.monotonic() < end:
        time.sleep(0.02)
    assert media.asked[1:] == [("DELETE", f"{INSIDE}/{SECRET}")]
    assert viewer.get("/preview/1/index.m3u8", headers=READ).status_code == 401


def test_all_connections_end_with_the_backend(viewer: TestClient, media: Media) -> None:
    viewer.post("/preview/1/whep", content=b"offer", headers=OFFER)
    viewer.__exit__()
    assert media.asked[-1] == ("DELETE", f"{INSIDE}/{SECRET}")


@pytest.mark.parametrize("place", ["http://evil.example/x", "/live/8602/whep/abcdefgh", "", "../x"])
def test_an_unknown_answer_is_not_followed(viewer: TestClient, media: Media, place: str) -> None:
    media.location = place
    answer = viewer.post("/preview/1/whep", content=b"offer", headers=OFFER)
    assert error_code(answer, 502) == "preview_unavailable"


def test_hls(viewer: TestClient, media: Media) -> None:
    answer = viewer.get("/preview/1/index.m3u8?_HLS_msn=3", headers=READ)
    assert (answer.status_code, answer.text) == (200, "#EXTM3U")
    assert answer.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in answer.headers
    assert media.asked == [
        ("GET", "http://media:8888/live/8601/index.m3u8?_HLS_msn=3&cookieCheck=1")
    ]
    for name in ("..%2f8602%2findex.m3u8", "index.html", "hls.min.js", "%2e%2e"):
        assert viewer.get(f"/preview/1/{name}", headers=READ).status_code == 404, name
    assert len(media.asked) == 1
    viewer.get("/preview/1/part.mp4?session=x", headers=READ)
    assert media.asked[1:] == [("GET", "http://media:8888/live/8601/part.mp4?session=x")]
    assert "Cookie" not in media.sent[1].headers  # it would be one of somebody else


def offer(viewer: TestClient, media: Media, secret: str, number: int) -> str:
    name = f"{secret}-connection-{number}"
    media.location = f"/live/8601/whep/{name}"
    headers = OFFER | {"Authorization": f"Bearer {secret}"}
    assert viewer.post("/preview/1/whep", content=b"offer", headers=headers).status_code == 201
    return name


def ended(media: Media) -> list[str]:
    return [address for method, address in media.asked if method == "DELETE"]


def test_the_oldest_connection_of_the_same_login_ends(viewer: TestClient, media: Media) -> None:
    offer(viewer, media, "control", 0)
    for number in range(preview.MOST_OWN_VIEWERS + 1):
        offer(viewer, media, "read", number)
    assert ended(media) == [f"{INSIDE}/read-connection-0"]


def test_reloading_a_page_does_not_end_the_picture_in_another_tab(
    viewer: TestClient, media: Media
) -> None:
    offer(viewer, media, "read", 0)  # goes on playing
    for number in range(1, 3 * preview.MOST_OWN_VIEWERS):
        media.gone.add(offer(viewer, media, "read", number))
    assert ended(media) == []
    assert len(previews_of(viewer.app)._viewers) <= preview.MOST_OWN_VIEWERS


def test_connections_that_have_ended_make_room_for_everybody(
    viewer: TestClient, media: Media, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preview, "MOST_VIEWERS", 3)
    offer(viewer, media, "read", 0)
    media.gone.add(offer(viewer, media, "read", 1))
    offer(viewer, media, "read", 2)
    offer(viewer, media, "control", 0)
    assert ended(media) == []
    offer(viewer, media, "control", 1)
    assert ended(media) == [f"{INSIDE}/read-connection-0"]


@pytest.mark.parametrize("answer", [400, 500, None])
def test_only_a_clear_answer_makes_a_connection_ended(
    viewer: TestClient, media: Media, monkeypatch: pytest.MonkeyPatch, answer: int | None
) -> None:
    def unsure(request: httpx.Request) -> httpx.Response:
        if request.method != "PATCH":
            return media(request)
        if answer is None:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(answer)

    transport = httpx.MockTransport(unsure)
    monkeypatch.setattr(previews_of(viewer.app), "http", httpx.AsyncClient(transport=transport))
    for number in range(preview.MOST_OWN_VIEWERS + 1):
        offer(viewer, media, "read", number)
    assert ended(media) == [f"{INSIDE}/read-connection-0"]


class BusyMedia:
    """Takes a moment for everything, or for ever, and knows which connections are there."""

    def __init__(self) -> None:
        self.there: set[str] = set()
        self.asked: list[str] = []
        self.made = 0
        self.silent: set[str] = set()  # methods that get no answer

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request.method)
        if request.method in self.silent:
            await asyncio.sleep(3600)
        await asyncio.sleep(0.01)
        name = request.url.path.rpartition("/")[2]
        if request.method == "POST":
            self.made += 1
            self.there.add(f"connection-{self.made}")
            place = f"/live/8601/whep/connection-{self.made}"
            return httpx.Response(201, headers={"Location": place})
        if name not in self.there:
            return httpx.Response(404)
        if request.method == "DELETE":
            self.there.remove(name)
        return httpx.Response(200)


Offers = Callable[[int], Awaitable[list[int]]]
Scene = Callable[[preview.Previews, BusyMedia, Offers], Awaitable[None]]


def play_busy(login: FakeLogin, monkeypatch: pytest.MonkeyPatch, scene: Scene) -> None:
    monkeypatch.setattr(preview, "CHECK_SECONDS", 0.05)
    monkeypatch.setattr(preview, "_port", lambda _, pipeline_id: 8600 + pipeline_id)
    settings = Settings(database_url="postgresql://nobody@127.0.0.1:1/nothing")
    app = create_app(settings, checks_login=login)
    previews, media = previews_of(app), BusyMedia()
    previews.http = httpx.AsyncClient(transport=httpx.MockTransport(media))
    previews.ending_http = httpx.AsyncClient(transport=httpx.MockTransport(media))

    async def main() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url=BASE_URL
        ) as browser:

            async def offers(number: int) -> list[int]:
                wanted = (
                    browser.post("/preview/1/whep", content=b"offer", headers=OFFER)
                    for _ in range(number)
                )
                return [answer.status_code for answer in await asyncio.gather(*wanted)]

            async with asyncio.timeout(30):
                await scene(previews, media, offers)

    asyncio.run(main())


def test_offers_at_the_same_time_keep_the_limit(
    login: FakeLogin, monkeypatch: pytest.MonkeyPatch
) -> None:
    most = preview.MOST_OWN_VIEWERS

    async def scene(previews: preview.Previews, media: BusyMedia, offers: Offers) -> None:
        for _ in range(5):
            assert await offers(most) == [201] * most
            assert len(previews._viewers) == len(media.there) == most
        # The first one makes room for all that came with it. A round asks 2 * most at the most.
        assert media.asked.count("PATCH") <= 4 * 3 * 2 * most
        assert media.asked.count("DELETE") == 4 * most
        assert not previews._making_room  # nothing stays in memory

    play_busy(login, monkeypatch, scene)


@pytest.mark.parametrize("silent", [{"PATCH"}, {"PATCH", "DELETE"}])
def test_a_silent_service_does_not_hold_offers_for_long(
    login: FakeLogin, monkeypatch: pytest.MonkeyPatch, silent: set[str]
) -> None:
    monkeypatch.setattr(preview, "STILL_THERE_SECONDS", 0.1)
    monkeypatch.setattr(preview, "ROOM_SECONDS", 0.5)
    most = preview.MOST_OWN_VIEWERS

    async def scene(previews: preview.Previews, media: BusyMedia, offers: Offers) -> None:
        await offers(most)
        media.silent = silent
        begun = time.monotonic()
        # Without an answer to DELETE nothing can end. Then nobody gets one more.
        assert await offers(most) == [502 if "DELETE" in silent else 201] * most
        assert time.monotonic() - begun < 5
        media.silent = set()
        assert await offers(1) == [201]
        assert len(previews._viewers) == len(media.there) == most
        gc.collect()  # an error can hold on to it until then
        assert not previews._making_room

    play_busy(login, monkeypatch, scene)


def test_a_logout_while_room_is_made(login: FakeLogin, monkeypatch: pytest.MonkeyPatch) -> None:
    most = preview.MOST_OWN_VIEWERS

    async def scene(previews: preview.Previews, media: BusyMedia, offers: Offers) -> None:
        await offers(most)
        media.silent = {"PATCH"}  # so that the logout comes in the middle
        media.asked.clear()
        waiting = asyncio.create_task(offers(5))
        while "PATCH" not in media.asked:
            await asyncio.sleep(0.01)
        login.ended.add(Credential.of("token", "read"))
        watching = asyncio.create_task(previews.run())
        assert await waiting == [502] * 5
        while previews._viewers:
            await asyncio.sleep(0.01)
        watching.cancel()
        assert media.there == set()
        gc.collect()  # an error can hold on to it until then
        assert not previews._making_room

    play_busy(login, monkeypatch, scene)


def test_a_slow_reader_is_cut_off(
    media: Media, login: FakeLogin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preview, "CHECK_SECONDS", 0.05)
    monkeypatch.setattr(preview, "_port", lambda _, pipeline_id: 8600 + pipeline_id)
    app = create_app(
        Settings(database_url="postgresql://nobody@127.0.0.1:1/nothing"), checks_login=login
    )
    previews = previews_of(app)
    previews.http = previews.ending_http = httpx.AsyncClient(transport=httpx.MockTransport(media))

    async def scene() -> None:
        scope = {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "server": ("127.0.0.1", 8000),
            "path": "/preview/1/part.mp4",
            "raw_path": b"/preview/1/part.mp4",
            "query_string": b"",
            "headers": [(b"host", b"127.0.0.1:8000"), (b"authorization", b"Bearer read")],
            "asgi": {"version": "3.0", "spec_version": "2.4"},
        }

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def never(message: Any) -> None:
            await asyncio.sleep(3600)

        stalled = [
            asyncio.create_task(app(dict(scope), receive, never))
            for _ in range(preview.MOST_OWN_ANSWERS)
        ]
        watching = asyncio.create_task(previews.run())
        await asyncio.sleep(0.5)
        assert not any(task.done() for task in stalled)
        status = []

        async def note(message: Any) -> None:
            status.append(message.get("status"))

        await app(dict(scope), receive, note)
        assert status[0] == 429
        login.ended.add(Credential.of("token", "read"))
        async with asyncio.timeout(5):
            await asyncio.gather(*stalled)
        watching.cancel()

    asyncio.run(scene())


def test_offers_that_wait_have_an_end_too(
    viewer: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preview, "MOST_OWN_ANSWERS", 0)
    answer = viewer.post("/preview/1/whep", content=b"offer", headers=OFFER)
    assert error_code(answer, 429) == "too_many_previews"


def test_a_service_that_takes_too_long(viewer: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(3600)
        raise AssertionError

    monkeypatch.setattr(preview, "ANSWER_SECONDS", 0.1)
    transport = httpx.MockTransport(slow)
    monkeypatch.setattr(previews_of(viewer.app), "http", httpx.AsyncClient(transport=transport))
    answer = viewer.post("/preview/1/whep", content=b"offer", headers=OFFER)
    assert error_code(answer, 502) == "preview_unavailable"


def test_large_offers_and_a_service_that_is_away(viewer: TestClient, media: Media) -> None:
    large = viewer.post("/preview/1/whep", content=b"x" * 70_000, headers=OFFER)
    assert error_code(large, 413) == "request_too_large"
    media.is_up = False
    for method, path in (("POST", "whep"), ("GET", "index.m3u8")):
        answer = viewer.request(method, f"/preview/1/{path}", headers=OFFER)
        assert error_code(answer, 502) == "preview_unavailable"
