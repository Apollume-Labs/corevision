"""The class names on a model come from the runtime, which alone reads the labels files."""

import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.infrastructure.runtime_client import RuntimeUnavailable
from app.services.class_names import ClassNames
from app.services.live import Live
from tests.fakes import FakeRuntime
from tests.helpers import API, own_connections

URL = f"{API}/models"


@pytest.fixture
def live(client: TestClient) -> Live:
    live: Live = client.app.state.services.live  # type: ignore[attr-defined]
    deadline = time.monotonic() + 5
    while not live.runtime_answers and time.monotonic() < deadline:
        time.sleep(0.01)  # the first comparison runs beside the test
    assert live.runtime_answers
    return live


def add(client: TestClient, name: str, labels_file: str | None = None) -> dict[str, Any]:
    body = {"name": name, "triton_model_name": "detector", "labels_file": labels_file}
    response = client.post(URL, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def classes(client: TestClient) -> list[list[str] | None]:
    return [model["classes"] for model in client.get(URL).json()]


def test_each_file_is_asked_once(client: TestClient, live: Live, runtime: FakeRuntime) -> None:
    runtime.label_files["birds.txt"] = ["owl"]
    assert add(client, "a")["classes"] == ["person", "bicycle"]
    for name, file in (("b", None), ("c", "birds.txt"), ("d", "birds.txt"), ("e", "gone.txt")):
        add(client, name, file)
    assert classes(client) == [["person", "bicycle"]] * 2 + [["owl"]] * 2 + [None]
    assert client.get(f"{URL}/3").json()["classes"] == ["owl"]
    assert runtime.labels_asked == [None, "birds.txt", "gone.txt"]


def test_answers_are_kept_only_briefly(
    client: TestClient, live: Live, runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(client, "a", "birds.txt")
    assert classes(client) == [None]
    runtime.label_files["birds.txt"] = ["owl"]
    now = time.monotonic
    monkeypatch.setattr("app.services.class_names.time.monotonic", lambda: now() + 6)
    assert classes(client) == [["owl"]]
    runtime.label_files["birds.txt"] = ["owl", "swan"]
    monkeypatch.setattr("app.services.class_names.time.monotonic", lambda: now() + 40)
    assert classes(client) == [["owl", "swan"]]


def test_a_missing_runtime_costs_at_most_one_question(
    client: TestClient, live: Live, runtime: FakeRuntime
) -> None:
    runtime.error = RuntimeUnavailable("gone")
    for name in "abc":
        add(client, name, f"{name}.txt")
    asked = len(runtime.labels_asked)
    assert classes(client) == [None] * 3
    assert len(runtime.labels_asked) == asked == 1
    live.runtime_answers = False  # known to be away: do not ask at all
    runtime.labels_asked.clear()
    add(client, "d", "d.txt")
    assert runtime.labels_asked == []


def test_a_slow_runtime_holds_up_neither_the_database_nor_others(
    client: TestClient, live: Live, runtime: FakeRuntime
) -> None:
    engine = client.app.state.services.engine  # type: ignore[attr-defined]
    asked, release, held = threading.Event(), threading.Event(), []

    def wait() -> None:
        held.append(own())
        asked.set()
        release.wait(10)

    runtime.before_labels = wait
    first = threading.Thread(target=add, args=(client, "a"))
    with own_connections(engine) as own:
        first.start()
        assert asked.wait(5)
        started = time.monotonic()
        assert classes(client) == [None]
        assert time.monotonic() - started < 3
        release.set()
        first.join()
    assert classes(client) == [["person", "bicycle"]]
    assert held == [0]


def test_what_is_known_without_asking(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, live = FakeRuntime(), Live()
    live.runtime_answers = True
    names = ClassNames(runtime, live)
    assert names.known(None) is None
    assert runtime.labels_asked == []
    names.of([None])
    assert names.known(None) == ["person", "bicycle"]
    now = time.monotonic
    monkeypatch.setattr("app.services.class_names.time.monotonic", lambda: now() + 40)
    assert names.known(None) is None
    assert runtime.labels_asked == [None]
