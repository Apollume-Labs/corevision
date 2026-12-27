"""Reports from the runtime, and the regular comparison with it. Rules: docs/adr/0003."""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.infrastructure.runtime_client import RuntimeFailed, RuntimeUnavailable
from app.models.pipeline import Pipeline, PipelineState
from app.schemas.runtime import RunStatus
from app.services.live import Live
from app.services.pipeline_state import transition
from app.services.runtime_sync import Reconciler
from tests.fakes import OFFLINE, FakeChecker, FakeRuntime
from tests.helpers import API, add_camera, add_pipeline, report, set_state, status_of

URL = f"{API}/pipelines"
S = PipelineState


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Any:
    class Clock:
        now = 1000.0

    monkeypatch.setattr("app.services.runtime_sync.time.monotonic", lambda: Clock.now)
    return Clock


@pytest.fixture
def reconciler(client: TestClient, clock: Any, engine: Engine, runtime: FakeRuntime) -> Reconciler:
    live: Live = client.app.state.services.live  # type: ignore[attr-defined]
    return Reconciler(engine, runtime, live)


def started(client: TestClient, name: str = "Entrance") -> int:
    pipeline_id = int(add_pipeline(client, name)["id"])
    assert client.post(f"{URL}/{pipeline_id}/start").status_code == 200
    return pipeline_id


def result(client: TestClient, pipeline_id: int) -> tuple[str, str | None]:
    body = client.get(f"{URL}/{pipeline_id}").json()
    return body["state"], body["last_error"]


def test_reports_change_the_state(client: TestClient) -> None:
    pipeline_id = started(client)
    report(client, status_of(pipeline_id, 1, "STARTING"))
    assert result(client, pipeline_id) == ("STARTING", None)
    report(client, status_of(pipeline_id, 1, "RUNNING"))
    assert result(client, pipeline_id) == ("RUNNING", None)
    report(client, status_of(pipeline_id, 1, "ERROR", last_error="lost rtsp://u:S3cretX@h/s"))
    assert result(client, pipeline_id) == ("ERROR", "lost rtsp://u:***@h/s")
    report(client, status_of(pipeline_id, 1, "RUNNING"))  # too late
    assert result(client, pipeline_id)[0] == "ERROR"


def test_reports_about_other_runs_are_ignored(client: TestClient) -> None:
    pipeline_id = started(client)
    client.post(f"{URL}/{pipeline_id}/restart")
    report(client, status_of(pipeline_id, 1, "ERROR"), status_of(99, 1, "RUNNING"))
    assert result(client, pipeline_id) == ("STARTING", None)


def test_the_database_is_written_only_when_something_changed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipeline_id = started(client)
    written = []
    monkeypatch.setattr(
        "app.api.internal.record", lambda _e, live, s: (written.append(s), live.recorded(s[0]))
    )
    for fps in (24.0, 25.0, 26.0):
        report(client, status_of(pipeline_id, 1, "RUNNING", cameras=[camera(1, fps=fps)]))
    assert len(written) == 1
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=[camera(1, online=False)]))
    assert len(written) == 2


def test_a_failed_write_is_tried_again(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline_id = started(client)

    def fail(*_: Any, **__: Any) -> None:
        raise RuntimeError("no database")

    with monkeypatch.context() as patch:
        patch.setattr("app.services.runtime_sync._record_state", fail)
        report(client, status_of(pipeline_id, 1, "RUNNING"), expect=500)
    report(client, status_of(pipeline_id, 1, "RUNNING"))
    assert result(client, pipeline_id)[0] == "RUNNING"


def camera(camera_id: int, *, online: bool = True, **fields: Any) -> dict[str, Any]:
    return {"camera_id": camera_id, "online": online, "reason": None, "fps": 25.0} | fields


def test_cameras_that_fail_and_come_back(client: TestClient) -> None:
    cameras = [add_camera(client, name)["id"] for name in ("one", "two")]
    pipeline_id = int(add_pipeline(client, camera_ids=cameras)["id"])
    client.post(f"{URL}/{pipeline_id}/start")

    def seen() -> list[tuple[str, str | None]]:
        return [(c["status"], c["status_reason"]) for c in client.get(f"{API}/cameras").json()]

    # Offline without a reason, before the pipeline runs, means nothing yet.
    waiting = [camera(c, online=False) for c in cameras]
    report(client, status_of(pipeline_id, 1, "STARTING", cameras=waiting))
    assert seen() == [("online", None)] * 2
    lost = [camera(1), camera(2, online=False, reason="stream not found")]
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=lost))
    assert seen() == [("online", None), ("offline", "stream not found")]
    assert result(client, pipeline_id)[0] == "RUNNING"
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=[camera(1), camera(2)]))
    assert seen() == [("online", None)] * 2


def listed(pipeline_id: int, run_id: int, state: str, **fields: Any) -> RunStatus:
    return RunStatus.model_validate(status_of(pipeline_id, run_id, state, **fields)["status"])


@pytest.mark.parametrize(
    ("before", "reported", "after"),
    [
        (S.STARTING, "RUNNING", "RUNNING"),
        (S.STARTING, "ERROR", "ERROR"),
        (S.RUNNING, "ERROR", "ERROR"),
        (S.RUNNING, "STOPPED", "ERROR"),
        (S.RUNNING, "RUNNING", "RUNNING"),
        (S.STOPPING, "STOPPED", "STOPPED"),
        (S.STOPPING, "ERROR", "STOPPED"),  # it broke just before the stop
        (S.ERROR, "ERROR", "ERROR"),
        (S.STOPPED, "STOPPED", "STOPPED"),
    ],
)
def test_the_state_of_the_runtime_wins(
    client: TestClient,
    engine: Engine,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    before: PipelineState,
    reported: str,
    after: str,
) -> None:
    pipeline_id = started(client)
    if before is S.STOPPED:
        set_state(engine, pipeline_id, S.STOPPING)
    if before is not S.STARTING:
        set_state(engine, pipeline_id, before)
    runtime.listed = [listed(pipeline_id, 1, reported)]
    reconciler.check()
    assert result(client, pipeline_id)[0] == after
    assert runtime.stopped == []


def test_a_run_that_disappeared(
    client: TestClient, engine: Engine, runtime: FakeRuntime, reconciler: Reconciler, clock: Any
) -> None:
    running, stopping = started(client, "a"), started(client, "b")
    set_state(engine, stopping, S.STOPPING)
    reconciler.check()
    clock.now += 9
    reconciler.check()
    assert (result(client, running)[0], result(client, stopping)[0]) == ("STARTING", "STOPPING")
    clock.now += 1
    reconciler.check()
    assert result(client, running) == ("ERROR", "The video runtime was restarted.")
    assert result(client, stopping) == ("STOPPED", None)


@pytest.mark.parametrize("error", [RuntimeUnavailable("x"), RuntimeFailed("x")])
def test_an_unreachable_runtime(
    client: TestClient,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    clock: Any,
    error: Exception,
) -> None:
    pipeline_id = started(client)
    reconciler.check()
    runtime.error = error
    clock.now += 14
    reconciler.check()
    assert result(client, pipeline_id)[0] == "STARTING"
    clock.now += 1
    reconciler.check()
    assert result(client, pipeline_id) == ("ERROR", "The video runtime cannot be reached.")
    # It comes back and still has the run, which the user was told is over.
    runtime.error = None
    runtime.listed = [listed(pipeline_id, 1, "RUNNING")]
    reconciler.check()
    assert (runtime.stopped, runtime.stopped_runs) == ([pipeline_id], [1])
    assert result(client, pipeline_id)[0] == "ERROR"


def test_a_process_that_cannot_be_ended_is_an_error(
    client: TestClient, engine: Engine, runtime: FakeRuntime, reconciler: Reconciler
) -> None:
    """It may still hold the GPU, so the pipeline must not look stopped."""
    pipeline_id = started(client)
    set_state(engine, pipeline_id, S.STOPPING)
    error = "The video process cannot be ended. Restart the video runtime."
    runtime.listed = [listed(pipeline_id, 1, "ERROR", last_error=error)]
    reconciler.check()
    assert result(client, pipeline_id) == ("ERROR", error)


def test_a_new_run_gets_its_time_also_when_the_runtime_is_away(
    client: TestClient, runtime: FakeRuntime, reconciler: Reconciler, clock: Any
) -> None:
    runtime.error = RuntimeUnavailable("x")
    clock.now += 100
    reconciler.check()
    runtime.error = None
    pipeline_id = started(client)
    runtime.error = RuntimeUnavailable("x")
    reconciler.check()
    clock.now += 14
    reconciler.check()
    assert result(client, pipeline_id)[0] == "STARTING"
    clock.now += 1
    reconciler.check()
    assert result(client, pipeline_id)[0] == "ERROR"


def test_a_pipeline_deleted_during_a_comparison_stays_forgotten(client: TestClient) -> None:
    pipeline_id = int(add_pipeline(client)["id"])
    live: Live = client.app.state.services.live  # type: ignore[attr-defined]
    client.delete(f"{URL}/{pipeline_id}")
    live.set_current(pipeline_id, 1)  # what a comparison does that has read the database before
    assert not live.update(listed(pipeline_id, 1, "RUNNING"))  # it has no such run
    assert live.running(pipeline_id) is None


def test_only_cameras_of_the_pipeline_are_changed(client: TestClient) -> None:
    pipeline_id = started(client)
    other = add_camera(client, "other")
    lost = [camera(c, online=False, reason="stream not found") for c in (other["id"], 1)]
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=lost))
    assert client.get(f"{API}/cameras/{other['id']}").json() == other
    assert client.get(f"{API}/cameras/1").json()["status"] == "offline"


def test_cameras_are_written_in_one_order(client: TestClient, engine: Engine) -> None:
    """Two pipelines with the same cameras in another order must not wait for each other."""
    ids = [add_camera(client, name)["id"] for name in "abc"]
    pipeline_id = int(add_pipeline(client, camera_ids=ids)["id"])
    client.post(f"{URL}/{pipeline_id}/start")
    own: Engine = client.app.state.services.engine  # type: ignore[attr-defined]
    written = []

    def note(_c: Any, _cursor: Any, statement: str, values: Any, *_: Any) -> None:
        if statement.startswith("UPDATE cameras"):
            written.append(next(v for k, v in values.items() if k.startswith("id")))

    sqlalchemy_event.listen(own, "before_cursor_execute", note)
    lost = [camera(c, online=False, reason="stream not found") for c in reversed(ids)]
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=lost))
    assert written == ids


def test_runs_that_nobody_wants_are_ended(
    client: TestClient, engine: Engine, runtime: FakeRuntime, reconciler: Reconciler
) -> None:
    pipeline_id = started(client)
    set_state(engine, pipeline_id, S.STOPPING)  # and then the backend was killed
    runtime.listed = [listed(pipeline_id, 1, "RUNNING"), listed(99, 4, "RUNNING")]
    reconciler.check()
    assert sorted(zip(runtime.stopped, runtime.stopped_runs, strict=True)) == [
        (pipeline_id, 1),
        (99, 4),
    ]
    assert result(client, pipeline_id) == ("STOPPED", None)


def test_an_old_run_is_ended_and_the_new_one_kept(
    client: TestClient, runtime: FakeRuntime, reconciler: Reconciler
) -> None:
    pipeline_id = started(client)
    client.post(f"{URL}/{pipeline_id}/restart")
    runtime.stopped.clear()
    runtime.stopped_runs.clear()
    runtime.listed = [listed(pipeline_id, 1, "RUNNING")]
    reconciler.check()
    assert runtime.stopped_runs == [1]
    assert result(client, pipeline_id)[0] == "STARTING"


def test_a_stuck_stop_that_fails_again_becomes_an_error(
    client: TestClient, engine: Engine, runtime: FakeRuntime, reconciler: Reconciler
) -> None:
    pipeline_id = started(client)
    set_state(engine, pipeline_id, S.STOPPING)
    runtime.listed = [listed(pipeline_id, 1, "STOPPING")]

    def fail(*_: int) -> None:
        raise RuntimeFailed("still there")

    runtime.stop = fail  # type: ignore[method-assign]
    reconciler.check()
    assert result(client, pipeline_id) == ("ERROR", "still there")


def test_run_numbers_continue_above_those_of_the_runtime(
    client: TestClient, engine: Engine, runtime: FakeRuntime, reconciler: Reconciler
) -> None:
    """A new database counts from 1, but a runtime that kept running remembers higher numbers."""
    pipeline_id = add_pipeline(client)["id"]
    runtime.listed = [listed(pipeline_id, 7, "RUNNING")]
    reconciler.check()
    assert runtime.stopped_runs == [7]
    client.post(f"{URL}/{pipeline_id}/start")
    assert runtime.started[-1].run_id == 8
    # A number that is not in the list is only known from the refusal.
    client.post(f"{URL}/{pipeline_id}/stop")
    runtime.error = RuntimeFailed("already stopped", known_run=20)
    client.post(f"{URL}/{pipeline_id}/start")
    runtime.error = None
    client.post(f"{URL}/{pipeline_id}/start")
    assert runtime.started[-1].run_id == 21
    with Session(engine) as db:
        assert db.scalars(select(Pipeline.run_id)).one() == 21
        assert transition(db, pipeline_id, 21, S.RUNNING)


def test_after_a_backend_restart_reports_count_again(
    client: TestClient, engine: Engine, runtime: FakeRuntime, clock: Any
) -> None:
    pipeline_id = started(client)
    live = Live()
    status = listed(pipeline_id, 1, "RUNNING")
    assert not live.update(status)
    runtime.listed = [status]
    Reconciler(engine, runtime, live).check()
    assert live.running(pipeline_id) is status
    assert result(client, pipeline_id)[0] == "RUNNING"


def test_the_comparison_runs_by_itself(
    client: TestClient, engine: Engine, runtime: FakeRuntime, settings: Any
) -> None:
    from app.main import create_app

    pipeline_id = started(client)
    runtime.listed = [listed(pipeline_id, 1, "RUNNING")]
    with TestClient(create_app(settings, runtime=runtime, poll_seconds=0.05)):
        deadline = time.monotonic() + 5
        while result(client, pipeline_id)[0] != "RUNNING" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert result(client, pipeline_id)[0] == "RUNNING"
        runtime.listed = [listed(pipeline_id, 1, "ERROR", last_error="Triton stopped.")]
        while result(client, pipeline_id)[0] != "ERROR" and time.monotonic() < deadline:
            time.sleep(0.05)
    assert result(client, pipeline_id) == ("ERROR", "Triton stopped.")


START = datetime(2030, 1, 1, tzinfo=UTC)


@pytest.fixture
def at(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], datetime]:
    """Sets the clock on the wall to so many hours after START."""

    class Wall:
        time = START

        @classmethod
        def now(cls, _: Any) -> datetime:
            return cls.time

    for module in ("live", "runtime_sync", "camera_service"):
        monkeypatch.setattr(f"app.services.{module}.datetime", Wall)

    def set_to(hours: float) -> datetime:
        Wall.time = START + timedelta(hours=hours)
        return Wall.time

    return set_to


def checked(client: TestClient, camera_id: int = 1) -> tuple[str, datetime]:
    body = client.get(f"{API}/cameras/{camera_id}").json()
    return body["status"], datetime.fromisoformat(body["checked_at"])


def running(client: TestClient, pipeline_id: int, *cameras: dict[str, Any]) -> None:
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=cameras or [camera(1)]))


@pytest.mark.parametrize("end", ["stop", "stop reported", "error", "away", "lost", "stop fails"])
def test_a_run_that_ends_leaves_the_time_of_its_last_report(
    client: TestClient,
    engine: Engine,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    clock: Any,
    at: Callable[[float], datetime],
    end: str,
) -> None:
    first = at(0)
    pipeline_id = started(client)
    running(client, pipeline_id)
    last = at(8)
    running(client, pipeline_id)
    assert checked(client) == ("online", first)  # not written at every report

    at(9)
    if end == "stop":
        client.post(f"{URL}/{pipeline_id}/stop")
    elif end == "stop reported":
        set_state(engine, pipeline_id, S.STOPPING)
        report(client, status_of(pipeline_id, 1, "STOPPED"))
    elif end == "error":
        report(client, status_of(pipeline_id, 1, "ERROR", last_error="Triton stopped."))
    elif end == "stop fails":
        runtime.error = RuntimeFailed("still there")
        client.post(f"{URL}/{pipeline_id}/stop")
    else:
        reconciler.check()
        runtime.error = RuntimeUnavailable("x") if end == "away" else None
        clock.now += 20
        reconciler.check()
    assert result(client, pipeline_id)[0] in ("STOPPED", "ERROR")
    assert checked(client) == ("online", last)


def test_the_listing_is_a_report_too_but_not_the_one_of_an_ended_run(
    client: TestClient,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    at: Callable[[float], datetime],
) -> None:
    at(0)
    pipeline_id = started(client)
    runtime.listed = [listed(pipeline_id, 1, "RUNNING", cameras=[camera(1)])]
    reconciler.check()
    last = at(8)
    reconciler.check()
    at(9)
    runtime.listed = [listed(pipeline_id, 1, "ERROR", cameras=[camera(1)])]
    reconciler.check()
    reconciler.check()
    assert checked(client) == ("online", last)


def test_no_time_is_invented_for_a_run_without_reports(
    client: TestClient, reconciler: Reconciler, clock: Any, at: Callable[[float], datetime]
) -> None:
    first = at(0)
    pipeline_id = started(client)
    reconciler.check()
    # Nothing is known about a camera that has not sent anything yet.
    waiting = [camera(1, online=False)]
    at(1)
    report(client, status_of(pipeline_id, 1, "STARTING", cameras=waiting))
    at(8)
    clock.now += 20
    reconciler.check()
    assert result(client, pipeline_id)[0] == "ERROR"
    assert checked(client) == ("online", first)


def test_a_newer_check_by_hand_stays(
    client: TestClient, checker: FakeChecker, at: Callable[[float], datetime]
) -> None:
    at(0)
    pipeline_id = started(client)
    running(client, pipeline_id)
    checker.result = OFFLINE
    by_hand = at(1)
    client.post(f"{API}/cameras/1/check")
    at(2)
    client.post(f"{URL}/{pipeline_id}/stop")
    assert checked(client) == ("offline", by_hand)


def test_a_report_after_a_check_by_hand_brings_its_state_too(
    client: TestClient, checker: FakeChecker, at: Callable[[float], datetime]
) -> None:
    """Otherwise the camera would be offline at a time when it was seen."""
    at(0)
    pipeline_id = started(client)
    running(client, pipeline_id)
    checker.result = OFFLINE
    at(1)
    client.post(f"{API}/cameras/1/check")
    last = at(2)
    running(client, pipeline_id)
    at(3)
    client.post(f"{URL}/{pipeline_id}/stop")
    assert checked(client) == ("online", last)


def test_a_camera_that_another_run_still_shows(
    client: TestClient, at: Callable[[float], datetime]
) -> None:
    at(0)
    first = started(client)
    second = int(add_pipeline(client, "Exit", camera_ids=[1])["id"])
    client.post(f"{URL}/{second}/start")
    running(client, second)
    at(1)
    running(client, first, camera(1, online=False, reason="stream not found"))
    seen_by_second = at(2)
    running(client, second)
    at(3)
    client.post(f"{URL}/{first}/stop")
    assert checked(client) == ("online", seen_by_second)  # the newest report of all counts
    last = at(4)
    running(client, second)
    client.post(f"{URL}/{second}/stop")
    assert checked(client) == ("online", last)


WRONG = "wrong user name or password"


def refused(camera_id: int = 1) -> dict[str, Any]:
    return camera(camera_id, online=False, reason=WRONG)


@pytest.mark.parametrize("known_before", [True, False])
def test_an_ended_run_does_not_undo_a_check_by_hand(
    client: TestClient,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    at: Callable[[float], datetime],
    known_before: bool,
) -> None:
    """The runtime lists it with its old reasons until the next start."""
    at(0)
    pipeline_id = started(client)
    seen = at(0.5)
    if known_before:
        report(client, status_of(pipeline_id, 1, "STARTING", cameras=[refused()]))
        at(1)
    # Otherwise the reason comes only with this final report.
    report(client, status_of(pipeline_id, 1, "ERROR", last_error=WRONG, cameras=[refused()]))
    assert result(client, pipeline_id) == ("ERROR", WRONG)
    assert checked(client) == ("offline", seen)

    by_hand = at(2)
    client.post(f"{API}/cameras/1/check")
    runtime.listed = [listed(pipeline_id, 1, "ERROR", last_error=WRONG, cameras=[refused()])]
    for hours in (3, 4):
        at(hours)
        reconciler.check()
        assert checked(client) == ("online", by_hand)


def test_an_ended_run_does_not_argue_with_a_running_one(
    client: TestClient,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    at: Callable[[float], datetime],
) -> None:
    at(0)
    first = started(client)
    second = int(add_pipeline(client, "Exit", camera_ids=[1])["id"])
    client.post(f"{URL}/{second}/start")
    at(1)
    report(client, status_of(first, 1, "ERROR", last_error=WRONG, cameras=[refused()]))
    assert checked(client)[0] == "offline"
    back = at(2)
    running(client, second)
    runtime.listed = [
        listed(second, 1, "RUNNING", cameras=[camera(1)]),
        listed(first, 1, "ERROR", last_error=WRONG, cameras=[refused()]),
    ]
    for hours in (3, 4):
        at(hours)
        reconciler.check()
        assert checked(client) == ("online", back)


def test_a_restarted_backend_does_not_believe_an_ended_run(
    client: TestClient,
    engine: Engine,
    runtime: FakeRuntime,
    clock: Any,
    at: Callable[[float], datetime],
) -> None:
    """It hears the old reasons for the first time then."""
    at(0)
    first = started(client)
    second = int(add_pipeline(client, "Exit", camera_ids=[1])["id"])
    client.post(f"{URL}/{second}/start")
    report(client, status_of(first, 1, "ERROR", last_error=WRONG, cameras=[refused()]))
    by_hand = at(1)
    client.post(f"{API}/cameras/1/check")
    runtime.listed = [
        listed(first, 1, "ERROR", last_error=WRONG, cameras=[refused()]),
        listed(second, 1, "RUNNING", cameras=[camera(1)]),
    ]
    restarted = Reconciler(engine, runtime, Live())
    for hours in (2, 3):
        at(hours)
        restarted.check()
        assert checked(client) == ("online", by_hand)


def test_a_check_by_hand_during_a_run(
    client: TestClient,
    runtime: FakeRuntime,
    reconciler: Reconciler,
    at: Callable[[float], datetime],
) -> None:
    at(0)
    pipeline_id = started(client)
    at(1)
    report(client, status_of(pipeline_id, 1, "RUNNING", cameras=[refused()]))
    status = listed(pipeline_id, 1, "RUNNING", cameras=[refused()])

    def checked_meanwhile() -> list[RunStatus]:
        at(3)
        client.post(f"{API}/cameras/1/check")
        at(4)
        return [status]

    # What the runtime says was asked for before the check.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runtime, "pipelines", checked_meanwhile)
        at(2)
        reconciler.check()
    assert checked(client) == ("online", START + timedelta(hours=3))
    runtime.listed = [status]
    later = at(5)
    reconciler.check()
    assert checked(client) == ("offline", later)


def test_a_report_that_was_overtaken_by_the_end(
    client: TestClient, at: Callable[[float], datetime]
) -> None:
    at(0)
    pipeline_id = started(client)
    end = at(1)
    report(client, status_of(pipeline_id, 1, "ERROR", last_error=WRONG, cameras=[refused()]))
    at(2)
    running(client, pipeline_id)
    assert checked(client) == ("offline", end)
    live: Live = client.app.state.services.live  # type: ignore[attr-defined]
    assert live.running(pipeline_id) is None


@pytest.mark.parametrize("end", ["reported", "lost"])
def test_each_transaction_writes_its_cameras_in_one_order(
    client: TestClient, engine: Engine, reconciler: Reconciler, clock: Any, end: str
) -> None:
    """Also when runs end, so that two that end together do not wait for each other."""
    ids = [add_camera(client, name)["id"] for name in "abcd"]
    both = []
    for name, cameras in (("one", [ids[3], ids[0], ids[2]]), ("two", [ids[2], ids[1]])):
        pipeline_id = int(add_pipeline(client, name, camera_ids=cameras)["id"])
        client.post(f"{URL}/{pipeline_id}/start")
        running(client, pipeline_id, *(camera(c) for c in cameras))
        both.append((pipeline_id, cameras))
    transactions: list[list[int]] = [[]]

    def note(_c: Any, _cursor: Any, statement: str, values: Any, *_: Any) -> None:
        if statement.startswith("UPDATE cameras"):
            transactions[-1].append(next(v for k, v in values.items() if k.startswith("id")))

    def committed(_: Any) -> None:
        transactions.append([])

    own: Engine = client.app.state.services.engine  # type: ignore[attr-defined]
    # The comparison uses the engine of the tests, reports use the one of the app.
    for used in (own, engine):
        sqlalchemy_event.listen(used, "before_cursor_execute", note)
        sqlalchemy_event.listen(used, "commit", committed)
    try:
        if end == "reported":
            for pipeline_id, cameras in both:
                gone = [refused(c) for c in cameras]
                report(client, status_of(pipeline_id, 1, "ERROR", cameras=gone))
        else:
            reconciler.check()
            clock.now += 20
            reconciler.check()
    finally:
        sqlalchemy_event.remove(engine, "before_cursor_execute", note)
        sqlalchemy_event.remove(engine, "commit", committed)
    written = [t for t in transactions if t]
    expected = [[ids[0], ids[2], ids[3]], [ids[1], ids[2]]] if end == "reported" else [ids]
    assert written == expected
