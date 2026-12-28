from ipaddress import IPv4Network
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from app.core.config import load_settings
from app.infrastructure.camera_checker import RtspCameraChecker
from app.models.pipeline import PipelineState
from tests.fakes import OFFLINE, FakeChecker
from tests.helpers import (
    API,
    AUTH,
    BASE_URL,
    add_camera,
    add_pipeline,
    emptied_after_commit,
    error_code,
    make_app,
    set_state,
)

URL = f"{API}/cameras"
SECRET = "rtsp://user:S3cretX@192.168.1.10/live"
MASKED = "rtsp://user:***@192.168.1.10/live"


def test_reachable_camera_is_online(client: TestClient) -> None:
    camera = add_camera(client, tags="door,front")
    assert camera["status"] == "online"
    assert camera["status_reason"] is None
    assert camera["checked_at"]
    assert client.get(f"{URL}/{camera['id']}").json() == camera


def test_unreachable_camera_is_saved_as_offline(client: TestClient, checker: FakeChecker) -> None:
    checker.result = OFFLINE
    camera = add_camera(client)
    assert (camera["status"], camera["status_reason"]) == ("offline", OFFLINE.reason)


def test_only_a_new_address_is_checked_again(client: TestClient, checker: FakeChecker) -> None:
    camera = add_camera(client)
    checker.result = OFFLINE
    path = f"{URL}/{camera['id']}"
    assert client.patch(path, json={"name": "New"}).json()["status"] == "online"
    assert len(checker.checked) == 1
    changed = client.patch(path, json={"rtsp_url": "rtsp://192.168.1.11/live"}).json()
    assert changed["status"] == "offline"
    assert checker.checked[1] == "rtsp://192.168.1.11/live"


def test_check_again_on_request(client: TestClient, checker: FakeChecker) -> None:
    checker.result = OFFLINE
    camera = add_camera(client, rtsp_url=SECRET)
    checker.result = type(OFFLINE)(status=type(OFFLINE.status).ONLINE)
    checked = client.post(f"{URL}/{camera['id']}/check").json()
    assert (checked["status"], checked["status_reason"]) == ("online", None)
    assert checker.checked == [SECRET, SECRET]
    assert error_code(client.post(f"{URL}/99/check"), 404) == "camera_not_found"


def test_password_is_masked_and_survives_a_round_trip(
    client: TestClient, checker: FakeChecker
) -> None:
    camera = add_camera(client, rtsp_url=SECRET)
    assert camera["rtsp_url"] == MASKED
    path = f"{URL}/{camera['id']}"
    assert client.patch(path, json={"rtsp_url": MASKED}).json()["rtsp_url"] == MASKED
    assert len(checker.checked) == 1
    client.patch(path, json={"rtsp_url": "rtsp://user:***@192.168.1.10/other"})
    assert checker.checked[1] == "rtsp://user:S3cretX@192.168.1.10/other"
    stolen = client.patch(path, json={"rtsp_url": "rtsp://user:***@192.168.6.6/live"})
    assert error_code(stolen, 422) == "masked_password"
    assert len(checker.checked) == 2


def test_masked_password_on_create(client: TestClient) -> None:
    response = client.post(URL, json={"name": "a", "rtsp_url": MASKED})
    assert error_code(response, 422) == "masked_password"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://x",
        "rtsp://",
        "rtsp:///live",
        "rtsp://host:0/live",
        "rtsp://host:70000/live",
        "rtsp://host:abc/live",
        "rtsp://user:pa/ss@host/live",
        "rtsp://user:12/S3cretY@192.168.1.10/live",
        "rtsp://user:p@ss@host/live",
        "rtsp://host/live,rtsp://u:S3cretY@host/x",
        "rtsp://ho st/live",
        "rtsp://host/live\r\nX: 1",
        "rtsp://host/caf\u00e9",
        "rtsp://[::1/live",
        "rtsp://host/" + "a" * 2048,
    ],
)
def test_bad_url(client: TestClient, url: str) -> None:
    for response in (
        client.post(URL, json={"name": "a", "rtsp_url": url}),
        client.patch(f"{URL}/{1}", json={"rtsp_url": url}),
    ):
        assert error_code(response, 422) == "validation_error"
        assert response.json()["error"]["details"]["fields"][0]["field"] == "rtsp_url"


@pytest.mark.parametrize("url", ["rtsps://cam.local:322/a?b=c", "rtsp://[fd00::1]:8554/live"])
def test_good_url(client: TestClient, url: str) -> None:
    assert add_camera(client, rtsp_url=url)["rtsp_url"] == url


@pytest.mark.parametrize(
    "fields",
    [
        {"name": ""},
        {"name": "  "},
        {"name": "a\x00b"},
        {"name": "a" * 101},
        {"name": None},
        {"rtsp_url": None},
        {"enabled": None},
        {"tags": "a" * 256},
        {"unknown": 1},
    ],
)
def test_bad_fields(client: TestClient, fields: dict[str, Any]) -> None:
    camera = add_camera(client)
    body = {"name": "b", "rtsp_url": SECRET, **fields}
    assert error_code(client.post(URL, json=body), 422) == "validation_error"
    patched = client.patch(f"{URL}/{camera['id']}", json=fields)
    assert error_code(patched, 422) == "validation_error"


def test_names_are_unique(client: TestClient) -> None:
    add_camera(client, "a")
    other = add_camera(client, "b")
    again = client.post(URL, json={"name": "a", "rtsp_url": SECRET})
    assert error_code(again, 409) == "name_taken"
    assert error_code(client.patch(f"{URL}/{other['id']}", json={"name": "a"}), 409) == "name_taken"


def test_tags_can_be_cleared(client: TestClient) -> None:
    camera = add_camera(client, tags="x")
    assert client.patch(f"{URL}/{camera['id']}", json={"tags": None}).json()["tags"] is None


def test_search_filter_and_pages(client: TestClient) -> None:
    for name, tags, enabled in (("a_1", "x", True), ("ab1", "50%", False), ("c\\d", None, True)):
        add_camera(client, name, tags=tags, enabled=enabled)

    def names(**params: Any) -> list[str]:
        response = client.get(URL, params=params)
        assert response.status_code == 200, response.text
        return [camera["name"] for camera in response.json()]

    assert names() == ["a_1", "ab1", "c\\d"]
    assert names(search="a_") == ["a_1"]
    assert names(search="%") == ["ab1"]
    assert names(search="\\") == ["c\\d"]
    assert names(search="A") == ["a_1", "ab1"]
    assert names(enabled=False) == ["ab1"]
    assert names(limit=1, offset=1) == ["ab1"]


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 501}, {"offset": -1}, {"offset": 2**63}, {"search": "\x00"}]
)
def test_page_limits(client: TestClient, params: dict[str, Any]) -> None:
    assert error_code(client.get(URL, params=params), 422) == "validation_error"


def test_id_out_of_range(client: TestClient) -> None:
    assert error_code(client.get(f"{URL}/{2**31}"), 422) == "validation_error"


@pytest.mark.parametrize("state", ["STARTING", "RUNNING", "STOPPING"])
def test_camera_in_use(client: TestClient, engine: Engine, state: str) -> None:
    camera = add_camera(client)
    pipeline = add_pipeline(client, camera_ids=[camera["id"]])
    for step in ("STARTING", "RUNNING", "STOPPING"):
        set_state(engine, pipeline["id"], PipelineState(step))
        if step == state:
            break
    path = f"{URL}/{camera['id']}"
    for response in (
        client.delete(path),
        client.patch(path, json={"enabled": False}),
        client.patch(path, json={"rtsp_url": "rtsp://192.168.1.99/x"}),
    ):
        assert error_code(response, 409) == "camera_in_use"
        assert "Entrance" in response.json()["error"]["message"]
        assert response.json()["error"]["details"]["pipelines"] == [
            {"id": pipeline["id"], "name": "Entrance"}
        ]
    # Harmless changes stay possible.
    unchanged = {"name": "Renamed", "enabled": True, "rtsp_url": camera["rtsp_url"]}
    assert client.patch(path, json=unchanged).json()["name"] == "Renamed"


def test_deleting_a_camera_of_an_inactive_pipeline(client: TestClient) -> None:
    first, second = add_camera(client, "One"), add_camera(client, "Two")
    pipeline = add_pipeline(client, camera_ids=[first["id"], second["id"]])
    assert client.delete(f"{URL}/{second['id']}").status_code == 204
    assert error_code(client.delete(f"{URL}/{second['id']}"), 404) == "camera_not_found"
    path = f"{API}/pipelines/{pipeline['id']}"
    after = client.get(path).json()
    assert after["camera_ids"] == [first["id"]]
    assert after["missing"] == ["camera 'Two'"]
    start = client.post(f"{path}/start")
    assert error_code(start, 409) == "pipeline_incomplete"
    assert "camera 'Two'" in start.json()["error"]["message"]
    # Choosing the cameras again repairs it.
    assert client.patch(path, json={"camera_ids": [first["id"]]}).json()["missing"] == []
    assert client.post(f"{path}/start").status_code == 200


@pytest.mark.parametrize(
    "stored",
    [
        "http://user:S3cret@192.168.1.10/live",
        "rtsp://user:S3 cret@192.168.1.10/live",
        "rtsp://user:12/S3cret@192.168.1.10/live",
        "rtsp://user:S3cret@192.168.1.10:99999/live",
        "rtsp://127.0.0.1:1/live?password=ab/S3cret",
        "S3cret",
    ],
)
def test_addresses_saved_by_older_versions(client: TestClient, engine: Engine, stored: str) -> None:
    camera_id = add_camera(client)["id"]
    with engine.begin() as connection:
        connection.execute(text("UPDATE cameras SET rtsp_url = :url"), {"url": stored})
    assert "cret" not in client.get(URL).text
    # No names to look up, and nothing outside this computer: slow answers would change the result.
    checker = RtspCameraChecker(5, (IPv4Network("127.0.0.0/8"),))
    app = make_app(load_settings(), checker=checker)
    with TestClient(app, base_url=BASE_URL, headers=AUTH) as real:
        checked = real.post(f"{URL}/{camera_id}/check")
    assert checked.status_code == 200, checked.text
    assert checked.json()["status"] == "offline"
    assert checked.json()["status_reason"]
    assert "cret" not in checked.text


def test_camera_deleted_while_its_check_is_stored(client: TestClient, engine: Engine) -> None:
    camera_id = add_camera(client)["id"]
    app = client.app
    assert isinstance(app, FastAPI)
    deleted = []

    def delete_first(_: Any, __: Any, statement: str, *___: Any) -> None:
        if statement.startswith("UPDATE cameras") and not deleted:
            deleted.append(True)
            with engine.begin() as other:
                other.execute(text("DELETE FROM cameras"))

    event.listen(app.state.services.engine, "before_cursor_execute", delete_first)
    response = client.post(f"{URL}/{camera_id}/check")
    assert deleted
    assert error_code(response, 404) == "camera_not_found"


def test_a_camera_that_is_deleted_right_after_a_change(client: TestClient, engine: Engine) -> None:
    with emptied_after_commit(engine, "cameras"):
        created = client.post(URL, json={"name": "Gate", "rtsp_url": SECRET})
    assert created.status_code == 201
    assert (created.json()["name"], created.json()["rtsp_url"]) == ("Gate", MASKED)

    path = f"{URL}/{add_camera(client)['id']}"
    with emptied_after_commit(engine, "cameras"):
        changed = client.patch(path, json={"name": "Door"})
    assert changed.status_code == 200
    assert changed.json()["name"] == "Door"
    assert changed.json()["updated_at"]
    assert error_code(client.get(path), 404) == "camera_not_found"
