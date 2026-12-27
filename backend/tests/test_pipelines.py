from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.infrastructure.runtime_client import RuntimeFailed
from app.models.pipeline import PipelineState
from app.services.pipeline_state import ACTIVE_STATES, TRANSITIONS, report_failure, transition
from tests.fakes import FakeRuntime
from tests.helpers import (
    API,
    AUTH,
    BASE_URL,
    add_camera,
    add_model,
    add_pipeline,
    emptied_after_commit,
    error_code,
    make_app,
    set_state,
)

URL = f"{API}/pipelines"
S = PipelineState


def state_of(client: TestClient, pipeline_id: int) -> str:
    return str(client.get(f"{URL}/{pipeline_id}").json()["state"])


def together(*calls: Any) -> list[Any]:
    """Run the calls at the same moment, each in its own thread."""
    barrier = Barrier(len(calls))

    def run(call: Any) -> Any:
        barrier.wait()
        return call()

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


def test_defaults(client: TestClient) -> None:
    cameras = [add_camera(client, name)["id"] for name in "abc"]
    pipeline = add_pipeline(client, camera_ids=list(reversed(cameras)))
    expected = {
        "camera_ids": list(reversed(cameras)),
        "batch_size": None,
        "infer_interval": 0,
        "threshold": 0.5,
        "tracker_enabled": True,
        "output_rtsp_port": 8601,
        "width": 1280,
        "height": 720,
        "state": "CREATED",
        "last_error": None,
        "missing": [],
    }
    assert expected.items() <= pipeline.items()
    assert client.get(URL).json() == [pipeline]


def test_an_automatic_batch_size_is_left_open(client: TestClient, runtime: FakeRuntime) -> None:
    a, b = add_camera(client, "a")["id"], add_camera(client, "b")["id"]
    path = f"{URL}/{add_pipeline(client, camera_ids=[a])['id']}"
    assert client.patch(path, json={"camera_ids": [b, a]}).json()["batch_size"] is None
    client.post(f"{path}/start")
    assert runtime.started[-1].batch_size is None  # it knows what the model can take
    client.post(f"{path}/stop")
    assert client.patch(path, json={"batch_size": 8}).json()["batch_size"] == 8
    client.post(f"{path}/start")
    assert runtime.started[-1].batch_size == 8
    client.post(f"{path}/stop")
    assert client.patch(path, json={"camera_ids": [a]}).json()["batch_size"] == 8
    assert client.patch(path, json={"batch_size": None}).json()["batch_size"] is None


@pytest.mark.parametrize(
    "fields",
    [
        {"camera_ids": []},
        {"camera_ids": [1, 1]},
        {"camera_ids": None},
        {"camera_ids": [0]},
        {"camera_ids": [2**31]},
        {"model_id": None},
        {"threshold": -0.1},
        {"threshold": 1.1},
        {"threshold": None},
        {"batch_size": 0},
        {"batch_size": 65},
        {"infer_interval": -1},
        {"infer_interval": None},
        {"width": 0},
        {"width": 1281},
        {"height": -720},
        {"height": 10000},
        {"output_rtsp_port": 1023},
        {"output_rtsp_port": 65536},
        {"tracker_enabled": None},
        {"name": None},
        {"state": "RUNNING"},
    ],
)
def test_bad_fields(client: TestClient, fields: dict[str, Any]) -> None:
    pipeline = add_pipeline(client)
    body = {"name": "b", "camera_ids": pipeline["camera_ids"], "model_id": pipeline["model_id"]}
    assert error_code(client.post(URL, json=body | fields), 422) == "validation_error"
    patched = client.patch(f"{URL}/{pipeline['id']}", json=fields)
    assert error_code(patched, 422) == "validation_error"
    assert client.get(f"{URL}/{pipeline['id']}").json() == pipeline


def test_nan_threshold(client: TestClient) -> None:
    pipeline = add_pipeline(client)
    response = client.patch(
        f"{URL}/{pipeline['id']}",
        content='{"threshold": NaN}',
        headers={"Content-Type": "application/json"},
    )
    assert error_code(response, 422) == "validation_error"


def test_unknown_references(client: TestClient) -> None:
    pipeline = add_pipeline(client)
    body = {"name": "b", "camera_ids": pipeline["camera_ids"], "model_id": pipeline["model_id"]}
    path = f"{URL}/{pipeline['id']}"
    missing = client.post(URL, json=body | {"camera_ids": [98, *body["camera_ids"], 99]})
    assert error_code(missing, 404) == "camera_not_found"
    assert missing.json()["error"]["details"] == {"camera_ids": [98, 99]}
    assert error_code(client.post(URL, json=body | {"model_id": 99}), 404) == "model_not_found"
    assert error_code(client.patch(path, json={"camera_ids": [99]}), 404) == "camera_not_found"
    assert error_code(client.patch(path, json={"model_id": 99}), 404) == "model_not_found"
    assert error_code(client.get(f"{URL}/99"), 404) == "pipeline_not_found"
    assert error_code(client.post(f"{URL}/99/start"), 404) == "pipeline_not_found"
    assert error_code(client.post(f"{URL}/99/stop"), 404) == "pipeline_not_found"
    assert error_code(client.delete(f"{URL}/99"), 404) == "pipeline_not_found"


def test_names_are_unique(client: TestClient) -> None:
    first, second = add_pipeline(client, "a"), add_pipeline(client, "b")
    body = {"name": "a", "camera_ids": first["camera_ids"], "model_id": first["model_id"]}
    assert error_code(client.post(URL, json=body), 409) == "name_taken"
    renamed = client.patch(f"{URL}/{second['id']}", json={"name": "a"})
    assert error_code(renamed, 409) == "name_taken"


def test_ports(client: TestClient) -> None:
    add_pipeline(client, "a", output_rtsp_port=8602)
    assert add_pipeline(client, "b")["output_rtsp_port"] == 8601
    third = add_pipeline(client, "c")
    assert third["output_rtsp_port"] == 8603
    body = {"name": "d", "camera_ids": third["camera_ids"], "model_id": third["model_id"]}
    for response in (
        client.post(URL, json=body | {"output_rtsp_port": 8602}),
        client.patch(f"{URL}/{third['id']}", json={"output_rtsp_port": 8602}),
    ):
        assert error_code(response, 409) == "port_taken"
        assert "'a'" in response.json()["error"]["message"]
    kept = client.patch(f"{URL}/{third['id']}", json={"output_rtsp_port": 8603})
    assert kept.status_code == 200


def test_full_port_range(client: TestClient, settings: Settings) -> None:
    small = settings.model_copy(update={"output_rtsp_port_max": settings.output_rtsp_port_min})
    first = add_pipeline(client, "a")
    body = {"name": "b", "camera_ids": first["camera_ids"], "model_id": first["model_id"]}
    with TestClient(make_app(small), base_url=BASE_URL, headers=AUTH) as limited:
        assert error_code(limited.post(URL, json=body), 409) == "no_free_port"


def test_simultaneous_creates_get_different_ports(client: TestClient) -> None:
    ids = {"camera_ids": [add_camera(client)["id"]], "model_id": add_model(client)["id"]}
    calls = [lambda i=i: client.post(URL, json={"name": f"p{i}", **ids}) for i in range(8)]
    ports = [response.json()["output_rtsp_port"] for response in together(*calls)]
    assert sorted(ports) == list(range(8601, 8609))


def test_lifecycle(client: TestClient, engine: Engine, runtime: FakeRuntime) -> None:
    camera = add_camera(client, rtsp_url="rtsp://user:S3cretX@192.168.1.10/live")
    pipeline_id = add_pipeline(client, camera_ids=[camera["id"]])["id"]
    path = f"{URL}/{pipeline_id}"
    assert error_code(client.post(f"{path}/stop"), 409) == "invalid_state"

    started = client.post(f"{path}/start")
    assert (started.status_code, started.json()["state"]) == (200, "STARTING")
    spec = runtime.started[0]
    assert spec.cameras[0].rtsp_url == "rtsp://user:S3cretX@192.168.1.10/live"
    assert "S3cretX" not in repr(spec)
    assert (spec.triton_model_name, spec.output_rtsp_port) == ("detector", 8601)
    assert error_code(client.post(f"{path}/start"), 409) == "invalid_state"

    set_state(engine, pipeline_id, S.RUNNING)
    assert client.get(path).json()["started_at"]
    stopped = client.post(f"{path}/stop").json()
    assert stopped["state"] == "STOPPED"
    assert stopped["stopped_at"]
    assert runtime.stopped == [pipeline_id]
    assert client.post(f"{path}/start").json()["state"] == "STARTING"
    assert client.post(f"{path}/stop").json()["state"] == "STOPPED"


def test_restart(client: TestClient, engine: Engine, runtime: FakeRuntime) -> None:
    pipeline_id = add_pipeline(client)["id"]
    path = f"{URL}/{pipeline_id}"
    client.post(f"{path}/start")
    set_state(engine, pipeline_id, S.RUNNING)
    assert client.post(f"{path}/restart").json()["state"] == "STARTING"
    assert runtime.stopped == [pipeline_id]
    first, second = runtime.started
    assert replace(first, run_id=second.run_id) == second
    assert runtime.stopped_runs == [first.run_id] != [second.run_id]
    set_state(engine, pipeline_id, S.STOPPING)
    assert error_code(client.post(f"{path}/restart"), 409) == "invalid_state"
    set_state(engine, pipeline_id, S.STOPPED)
    assert client.post(f"{path}/restart").json()["state"] == "STARTING"
    assert len(runtime.stopped) == 1


def test_without_a_runtime_start_fails_honestly(client: TestClient, settings: Settings) -> None:
    pipeline_id = add_pipeline(client)["id"]
    with TestClient(make_app(settings), base_url=BASE_URL, headers=AUTH) as real:
        response = real.post(f"{URL}/{pipeline_id}/start")
    assert error_code(response, 503) == "runtime_unavailable"
    after = client.get(f"{URL}/{pipeline_id}").json()
    assert after["state"] == "ERROR"
    assert "runtime" in after["last_error"]
    assert after["started_at"] is None
    # A fixed cause is enough to start again.
    again = client.post(f"{URL}/{pipeline_id}/start").json()
    assert (again["state"], again["last_error"]) == ("STARTING", None)


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (RuntimeFailed("cannot open rtsp://u:S3cretX@h/x"), 502, "runtime_failed"),
        (KeyError("bug"), 500, "internal_error"),
    ],
)
def test_runtime_errors_are_recorded(
    client: TestClient, runtime: FakeRuntime, error: Exception, status: int, code: str
) -> None:
    pipeline_id = add_pipeline(client)["id"]
    path = f"{URL}/{pipeline_id}"
    runtime.error = error
    response = client.post(f"{path}/start")
    assert error_code(response, status) == code
    after = client.get(path)
    assert after.json()["state"] == "ERROR"
    assert after.json()["last_error"]
    assert "S3cretX" not in response.text + after.text
    runtime.error = None
    client.post(f"{path}/start")
    runtime.error = error
    assert error_code(client.post(f"{path}/stop"), status) == code
    assert state_of(client, pipeline_id) == "ERROR"


def test_stop_while_the_runtime_is_launching(client: TestClient, runtime: FakeRuntime) -> None:
    pipeline_id = add_pipeline(client)["id"]
    path = f"{URL}/{pipeline_id}"
    launch = runtime.start

    def slow_start(spec: Any) -> None:
        launch(spec)
        assert client.post(f"{path}/stop").json()["state"] == "STOPPED"

    runtime.start = slow_start  # type: ignore[method-assign]
    assert client.post(f"{path}/start").json()["state"] == "STOPPED"
    # Stopped once by the request and once more after the launch, so nothing is left running.
    assert runtime.stopped == [pipeline_id, pipeline_id]


def test_disabled_camera(client: TestClient) -> None:
    camera = add_camera(client, "Yard", enabled=False)
    pipeline = add_pipeline(client, camera_ids=[camera["id"]])
    response = client.post(f"{URL}/{pipeline['id']}/start")
    assert error_code(response, 409) == "camera_disabled"
    assert "Yard" in response.json()["error"]["message"]
    assert state_of(client, pipeline["id"]) == "CREATED"


@pytest.mark.parametrize("state", [S.STARTING, S.RUNNING, S.STOPPING])
def test_active_pipeline_is_protected(client: TestClient, engine: Engine, state: S) -> None:
    pipeline = add_pipeline(client)
    path = f"{URL}/{pipeline['id']}"
    for step in (S.STARTING, S.RUNNING, S.STOPPING):
        set_state(engine, pipeline["id"], step)
        if step == state:
            break
    before = client.get(path).json()
    refused = client.patch(path, json={"threshold": 0.9})
    assert error_code(refused, 409) == "pipeline_active"
    assert "Entrance" in refused.json()["error"]["message"]
    assert error_code(client.delete(path), 409) == "pipeline_active"
    assert client.get(path).json() == before
    set_state(engine, pipeline["id"], S.ERROR)
    assert client.delete(path).status_code == 204


def test_transition_table(client: TestClient, engine: Engine) -> None:
    assert {S.STARTING, S.RUNNING, S.STOPPING} == ACTIVE_STATES
    allowed = {(a, b) for b, sources in TRANSITIONS.items() for a in sources}
    assert allowed == {
        (S.CREATED, S.STARTING),
        (S.STOPPED, S.STARTING),
        (S.ERROR, S.STARTING),
        (S.STARTING, S.RUNNING),
        (S.STARTING, S.STOPPING),
        (S.RUNNING, S.STOPPING),
        (S.STOPPING, S.STOPPED),
        *((state, S.ERROR) for state in S),
    }
    pipeline_id = add_pipeline(client)["id"]
    with Session(engine) as db:
        assert not transition(db, pipeline_id, 0, S.RUNNING)
        assert not transition(db, pipeline_id, 1, S.ERROR)
        assert not report_failure(db, pipeline_id, 0, "only a started run can fail")
        assert transition(db, pipeline_id, 0, S.ERROR, error="lost rtsp://u:S3cretX@h/x")
        db.commit()
    assert client.get(f"{URL}/{pipeline_id}").json()["last_error"] == "lost rtsp://u:***@h/x"


@pytest.mark.parametrize("_round", range(10))
def test_one_winner_on_simultaneous_starts(
    client: TestClient, runtime: FakeRuntime, _round: int
) -> None:
    path = f"{URL}/{add_pipeline(client)['id']}/start"
    responses = together(*[lambda: client.post(path)] * 4)
    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
    assert len(runtime.started) == 1


@pytest.mark.parametrize("_round", range(10))
@pytest.mark.parametrize("target", ["camera", "model", "pipeline", "disable", "edit"])
def test_start_against_a_conflicting_change(client: TestClient, target: str, _round: int) -> None:
    pipeline = add_pipeline(client)
    path = f"{URL}/{pipeline['id']}"
    camera = f"{API}/cameras/{pipeline['camera_ids'][0]}"
    changes = {
        "camera": lambda: client.delete(camera),
        "model": lambda: client.delete(f"{API}/models/{pipeline['model_id']}"),
        "pipeline": lambda: client.delete(path),
        "disable": lambda: client.patch(camera, json={"enabled": False}),
        "edit": lambda: client.patch(path, json={"threshold": 0.9}),
    }
    start, change = together(lambda: client.post(f"{path}/start"), changes[target])
    if target == "edit":
        assert start.status_code == 200
        assert change.status_code in (200, 409)
    else:
        assert (start.status_code, change.status_code // 100) in {(200, 4), (409, 2), (404, 2)}


@pytest.mark.parametrize("fails", [True, False])
def test_a_late_first_run_does_not_touch_the_second(
    client: TestClient, engine: Engine, runtime: FakeRuntime, fails: bool
) -> None:
    pipeline = add_pipeline(client)
    path = f"{URL}/{pipeline['id']}"
    launch = runtime.start

    def slow_first_start(spec: Any) -> None:
        launch(spec)
        if len(runtime.started) > 1:
            return
        assert client.post(f"{path}/stop").json()["state"] == "STOPPED"
        assert client.post(f"{path}/start").json()["state"] == "STARTING"
        set_state(engine, pipeline["id"], S.RUNNING)
        if fails:
            raise RuntimeFailed("the first run was interrupted")

    runtime.start = slow_first_start  # type: ignore[method-assign]
    client.post(f"{path}/start")
    after = client.get(path).json()
    assert (after["state"], after["last_error"]) == ("RUNNING", None)
    first, second = (spec.run_id for spec in runtime.started)
    assert first != second
    assert second not in runtime.stopped_runs
    camera = f"{API}/cameras/{pipeline['camera_ids'][0]}"
    assert error_code(client.delete(camera), 409) == "camera_in_use"


def test_stop_during_launch_is_not_a_failure(client: TestClient, runtime: FakeRuntime) -> None:
    path = f"{URL}/{add_pipeline(client)['id']}"

    def interrupted_start(_: Any) -> None:
        assert client.post(f"{path}/stop").json()["state"] == "STOPPED"
        raise RuntimeFailed("interrupted by stop")

    runtime.start = interrupted_start  # type: ignore[method-assign]
    response = client.post(f"{path}/start")
    assert (response.status_code, response.json()["state"]) == (200, "STOPPED")
    assert client.get(path).json()["last_error"] is None


@pytest.mark.parametrize("error", [RuntimeFailed("could not stop"), KeyError("bug")])
def test_a_launch_that_outlives_a_failed_stop_is_cleaned_up(
    client: TestClient, runtime: FakeRuntime, error: Exception
) -> None:
    pipeline = add_pipeline(client)
    path = f"{URL}/{pipeline['id']}"
    launch = runtime.start

    def slow_start(spec: Any) -> None:
        launch(spec)
        runtime.error = error
        assert client.post(f"{path}/stop").status_code >= 500
        runtime.error = None

    runtime.start = slow_start  # type: ignore[method-assign]
    assert client.post(f"{path}/start").json()["state"] == "ERROR"
    # Once by the request that failed, once more after the launch.
    assert len(runtime.stopped) == 2


def test_a_pipeline_that_is_deleted_right_after_a_change(
    client: TestClient, engine: Engine
) -> None:
    camera, model = add_camera(client)["id"], add_model(client)["id"]
    body = {"name": "Entrance", "camera_ids": [camera], "model_id": model}
    with emptied_after_commit(engine, "pipelines"):
        created = client.post(URL, json=body)
    assert created.status_code == 201
    assert body.items() <= created.json().items()

    path = f"{URL}/{client.post(URL, json=body).json()['id']}"
    with emptied_after_commit(engine, "pipelines"):
        changed = client.patch(path, json={"name": "Exit"})
    assert changed.status_code == 200
    assert (body | {"name": "Exit"}).items() <= changed.json().items()
    assert changed.json()["updated_at"]
    assert error_code(client.get(path), 404) == "pipeline_not_found"


def test_the_answer_to_a_change_shows_the_new_parts(client: TestClient) -> None:
    pipeline = add_pipeline(client)
    path = f"{URL}/{pipeline['id']}"
    client.delete(f"{API}/cameras/{pipeline['camera_ids'][0]}")
    client.delete(f"{API}/models/{pipeline['model_id']}")
    assert len(client.get(path).json()["missing"]) == 2
    parts = {"camera_ids": [add_camera(client)["id"]], "model_id": add_model(client)["id"]}
    changed = client.patch(path, json=parts).json()
    assert (parts | {"missing": []}).items() <= changed.items()
    assert client.get(path).json() == changed
