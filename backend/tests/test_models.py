from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.models.model import ModelStatus
from app.models.pipeline import PipelineState
from app.services.live import Live
from tests.fakes import FakeRuntime, FakeTriton
from tests.helpers import (
    API,
    add_model,
    add_pipeline,
    emptied_after_commit,
    error_code,
    own_connections,
    set_state,
)

URL = f"{API}/models"


def test_status_follows_triton(client: TestClient, triton: FakeTriton) -> None:
    model = add_model(client)
    assert model["status"] == "available"
    triton.models = {}
    assert client.get(URL).json()[0]["status"] == "missing"
    triton.models = {("detector", "1"): ModelStatus.ERROR}
    assert client.get(f"{URL}/{model['id']}").json()["status"] == "error"
    triton.up = False
    response = client.get(URL)
    assert response.status_code == 200
    assert response.json()[0]["status"] == "error"


def test_registering_needs_the_model_in_triton(client: TestClient, triton: FakeTriton) -> None:
    unknown = client.post(URL, json={"name": "x", "triton_model_name": "nope"})
    assert error_code(unknown, 404) == "triton_model_not_found"
    triton.up = False
    down = client.post(URL, json={"name": "x", "triton_model_name": "detector"})
    assert error_code(down, 503) == "triton_unavailable"
    assert client.get(URL).json() == []


def test_the_labels_file_must_belong_to_the_model(
    client: TestClient, live: Live, triton: FakeTriton, runtime: FakeRuntime
) -> None:
    runtime.label_files["parts.txt"] = ["bolt", "nut", "washer"]
    triton.classes = 3
    body = {"triton_model_name": "detector", "labels_file": "parts.txt"}
    good = {"status": "available", "model_classes": 3, "classes": ["bolt", "nut", "washer"]}
    assert client.post(f"{URL}/check", json=body).json() == {**good, "matches": True}
    wrong = {"triton_model_name": "detector"}  # the built-in names, 2 of them here
    assert client.post(f"{URL}/check", json=wrong).json()["matches"] is False
    refused = client.post(URL, json={"name": "Parts", **wrong})
    assert error_code(refused, 422) == "classes_do_not_match"
    assert client.get(URL).json() == []
    assert client.post(URL, json={"name": "Parts", **body}).status_code == 201


def test_a_check_says_what_is_not_known(client: TestClient, triton: FakeTriton) -> None:
    body = {"triton_model_name": "detector"}
    found = client.post(f"{URL}/check", json=body).json()
    assert (found["status"], found["model_classes"], found["matches"]) == ("available", None, None)
    found = client.post(f"{URL}/check", json={"triton_model_name": "nope"}).json()
    assert (found["status"], found["model_classes"], found["matches"]) == ("missing", None, None)
    triton.up = False
    assert error_code(client.post(f"{URL}/check", json=body), 503) == "triton_unavailable"


def test_names_in_triton(client: TestClient, triton: FakeTriton) -> None:
    assert client.get(f"{URL}/triton").json() == ["detector"]
    triton.up = False
    assert error_code(client.get(f"{URL}/triton"), 503) == "triton_unavailable"


def test_names_are_unique(client: TestClient) -> None:
    add_model(client, "a")
    again = client.post(URL, json={"name": "a", "triton_model_name": "detector"})
    assert error_code(again, 409) == "name_taken"


@pytest.mark.parametrize(
    "fields",
    [
        {"task": "classifier"},
        {"input_shape": "640"},
        {"input_shape": "0x640"},
        {"input_shape": "640x640x3"},
        {"triton_model_name": "../secret"},
        {"triton_model_version": "one"},
        {"triton_model_version": "0"},
        {"labels_file": "/etc/passwd"},
        {"labels_file": "../labels.txt"},
        {"labels_file": "coco/labels.txt"},
        {"name": ""},
        {"unknown": 1},
    ],
)
def test_bad_fields(client: TestClient, fields: dict[str, Any]) -> None:
    body = {"name": "a", "triton_model_name": "detector", **fields}
    assert error_code(client.post(URL, json=body), 422) == "validation_error"


def test_good_fields(client: TestClient) -> None:
    body = {
        "name": "a",
        "triton_model_name": "detector",
        "input_shape": "640x480",
        "labels_file": "labels.txt",
        "parser_type": "yolo",
    }
    assert body.items() <= client.post(URL, json=body).json().items()


def test_delete_rules(client: TestClient, engine: Engine) -> None:
    pipeline = add_pipeline(client)
    path = f"{URL}/{pipeline['model_id']}"
    set_state(engine, pipeline["id"], PipelineState.STARTING)
    refused = client.delete(path)
    assert error_code(refused, 409) == "model_in_use"
    assert "Entrance" in refused.json()["error"]["message"]
    set_state(engine, pipeline["id"], PipelineState.ERROR)
    assert client.delete(path).status_code == 204
    after = client.get(f"{API}/pipelines/{pipeline['id']}").json()
    assert after["model_id"] is None
    assert after["missing"] == ["model 'Entrance model'"]
    start = client.post(f"{API}/pipelines/{pipeline['id']}/start")
    assert error_code(start, 409) == "pipeline_incomplete"
    assert "model 'Entrance model'" in start.json()["error"]["message"]


def test_reading_models_keeps_no_connection_and_asks_triton_once(
    client: TestClient, triton: FakeTriton
) -> None:
    for name in "abc":
        add_model(client, name)
    app = client.app
    assert isinstance(app, FastAPI)
    held: list[int] = []
    with own_connections(app.state.services.engine) as own:
        triton.before_answer = lambda: held.append(own())
        for path in (URL, f"{URL}/1"):
            triton.calls = 0
            assert client.get(path).status_code == 200
            assert triton.calls == 1
    assert held == [0, 0]


def test_a_model_that_is_deleted_right_after_it_was_added(
    client: TestClient, engine: Engine
) -> None:
    with emptied_after_commit(engine, "models"):
        created = client.post(URL, json={"name": "People", "triton_model_name": "detector"})
    assert created.status_code == 201
    assert (created.json()["name"], created.json()["status"]) == ("People", "available")
    assert client.get(URL).json() == []
