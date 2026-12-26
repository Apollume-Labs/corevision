"""The rules of docs/adr/0003, with real child processes that only pretend to handle video."""

import asyncio
import logging
import socket
import time
from pathlib import Path

import pytest

from nightglass_runtime import supervisor as supervisor_module
from nightglass_runtime.contract import Refused, Start
from nightglass_runtime.run import MAX_LOG_LINES, Limits
from tests.conftest import (
    PASSWORD,
    Bench,
    FakeEngine,
    RunScenario,
    free_port,
    refused,
    start_request,
)


def test_run_from_start_to_stop(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        first = await bench.supervisor.start(start_request())
        assert (first["state"], first["run_id"]) == ("STARTING", 1)
        await bench.wait_for("RUNNING")
        async with asyncio.timeout(10):
            while bench.status()["metrics"]["avg_inference_latency_ms"] is None:
                await asyncio.sleep(0.01)
        status = bench.status()
        assert status["cameras"][0]["fps"] == 25.0
        assert status["metrics"] == {
            "avg_inference_latency_ms": 12.5,
            "frames_dropped": 2,
            "pipeline_uptime_seconds": 0,
        }
        stopped = await bench.supervisor.stop(1, 1)
        assert stopped["state"] == "STOPPED"
        assert stopped["last_error"] is None
        assert stopped["cameras"] == [
            {"camera_id": 3, "online": False, "reason": None, "fps": None, "frames_dropped": 2}
        ]
        assert stopped["metrics"] == {
            "avg_inference_latency_ms": None,
            "frames_dropped": 2,
            "pipeline_uptime_seconds": None,
        }
        messages = bench.outbox.take()
        states = [m["status"]["state"] for m in messages if m["type"] == "status"]  # type: ignore[index]
        assert list(dict.fromkeys(states)) == ["RUNNING", "STOPPING", "STOPPED"]
        events = [m for m in messages if m["type"] == "detections"]
        assert events[0]["run_id"] == 1
        assert events[0]["event"]["camera_id"] == 3  # type: ignore[index]

    play(scenario)


def test_same_start_twice_is_one_run(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        start = start_request()
        both = await asyncio.gather(bench.supervisor.start(start), bench.supervisor.start(start))
        assert [status["run_id"] for status in both] == [1, 1]
        assert len(bench.engine.folders) == 1

    play(scenario)


def test_newer_start_replaces_the_active_run(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        port = free_port()
        await bench.supervisor.start(start_request(run_id=1, port=port))
        await bench.wait_for("RUNNING")
        old = bench.supervisor._runs[1]
        # The same port: it must be free again by the time the new run needs it.
        status = await bench.supervisor.start(start_request(run_id=2, port=port))
        assert (old.state, status["run_id"], status["state"]) == ("STOPPED", 2, "STARTING")
        await bench.wait_for("RUNNING")

    play(scenario)


def test_older_start_is_refused_and_told_the_current_run(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request(run_id=5))
        body = await refused(bench.supervisor.start(start_request(run_id=4)))
        assert (body["status"], body["code"]) == (409, "run_stopped")
        assert body["details"] == {"run_id": 5}
        assert (await bench.wait_for("RUNNING"))["run_id"] == 5

    play(scenario)


def test_overlapping_starts_end_with_the_newest(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        starts = [bench.supervisor.start(start_request(run_id=i)) for i in (2, 3, 1)]
        results = await asyncio.gather(*starts, return_exceptions=True)
        assert isinstance(results[2], Refused)
        assert (await bench.wait_for("RUNNING"))["run_id"] == 3

    play(scenario)


def test_stop_before_start_wins(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        answer = await bench.supervisor.stop(1, 7)
        assert answer == {"pipeline_id": 1, "run_id": 7, "state": "STOPPED"}
        body = await refused(bench.supervisor.start(start_request(run_id=7)))
        assert (body["code"], body["details"]) == ("run_stopped", {"run_id": 7})
        assert bench.supervisor.list() == []
        assert (await bench.supervisor.start(start_request(run_id=8)))["run_id"] == 8

    play(scenario)


def test_stop_for_the_new_run_while_the_old_one_is_ending(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request(run_id=1))
        await bench.wait_for("RUNNING")
        starting = asyncio.create_task(bench.supervisor.start(start_request(run_id=2)))
        await asyncio.sleep(0)
        await bench.supervisor.stop(1, 2)
        assert (await refused(starting))["code"] == "run_stopped"
        assert bench.status()["state"] == "STOPPED"

    play(scenario)


def test_stop_for_another_run_touches_nothing(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request(run_id=5))
        await bench.wait_for("RUNNING")
        for other in (4, 6):
            assert (await bench.supervisor.stop(1, other))["state"] == "STOPPED"
            assert bench.status()["state"] == "RUNNING"

    play(scenario)


def test_ended_runs_stay_listed(play: RunScenario) -> None:
    """After a database reset, the backend continues with a number above the ones listed."""

    async def scenario(bench: Bench) -> None:
        for pipeline_id, run_id in ((1, 9), (2, 4)):
            await bench.supervisor.start(start_request(pipeline_id, run_id))
            await bench.supervisor.stop(pipeline_id, run_id)
        listed = [(s["pipeline_id"], s["run_id"], s["state"]) for s in bench.supervisor.list()]
        assert listed == [(1, 9, "STOPPED"), (2, 4, "STOPPED")]

    play(scenario)


def test_stop_during_launch(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        assert (await bench.supervisor.stop(1, 1))["state"] == "STOPPED"

    play(scenario)


def test_two_stops_at_once(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        await bench.wait_for("RUNNING")
        answers = await asyncio.gather(*(bench.supervisor.stop(1, 1) for _ in range(2)))
        assert [a["state"] for a in answers] == ["STOPPED", "STOPPED"]

    play(scenario)


def test_a_crash_is_an_error_and_touches_no_other_pipeline(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request(1))
        await bench.wait_for("RUNNING", 1)
        bench.engine.behaviour = "crash"
        await bench.supervisor.start(start_request(2))
        status = await bench.wait_for("ERROR", 2)
        assert status["last_error"] == "The video process ended unexpectedly (code 7)."
        assert bench.status(1)["state"] == "RUNNING"
        # A failed run stays failed when it is stopped, and a newer one can follow.
        assert (await bench.supervisor.stop(2, 1))["state"] == "ERROR"
        bench.engine.behaviour = "normal"
        await bench.supervisor.start(start_request(2, 2))
        await bench.wait_for("RUNNING", 2)

    play(scenario)


def test_crash_before_reading_the_request(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        status = await bench.wait_for("ERROR")
        assert status["last_error"].startswith("The video process ")

    play(scenario, "crash_at_once")


def test_the_workers_own_error_is_shown_without_password(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        status = await bench.wait_for("ERROR")
        assert status["last_error"] == "cannot open rtsp://***@192.168.1.20/s"

    play(scenario, "error")


def test_a_program_that_cannot_be_started(play: RunScenario) -> None:
    class Missing(FakeEngine):
        def prepare(self, start: Start, folder: Path) -> list[str]:
            return [str(folder / "missing")]

    async def scenario(bench: Bench) -> None:
        bench.supervisor.engine = Missing()
        await bench.supervisor.start(start_request())
        status = await bench.wait_for("ERROR")
        assert "could not run" in status["last_error"]

    play(scenario)


def test_a_process_that_ignores_the_stop_is_killed(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        await bench.wait_for("RUNNING")
        process = bench.supervisor._runs[1]._process
        began = time.monotonic()
        assert (await bench.supervisor.stop(1, 1))["state"] == "STOPPED"
        assert 0.4 < time.monotonic() - began < 5
        assert process is not None and process.returncode is not None

    play(scenario, "ignores_stop", Limits(stop=0.5))


def test_a_process_that_says_nothing_is_an_error(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        status = await bench.wait_for("ERROR")
        assert status["last_error"] == "The video process stopped responding."

    play(scenario, "silent", Limits(first_report=0.5))


def test_port_of_another_pipeline(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        port = free_port()
        await bench.supervisor.start(start_request(1, port=port))
        body = await refused(bench.supervisor.start(start_request(2, port=port)))
        assert (body["status"], body["code"]) == (409, "port_in_use")
        await bench.supervisor.stop(1, 1)
        await bench.supervisor.start(start_request(2, port=port))

    play(scenario)


def test_port_of_another_program(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        with socket.socket() as other:
            other.bind(("", 0))
            other.listen()
            start = start_request(port=other.getsockname()[1])
            assert (await refused(bench.supervisor.start(start)))["code"] == "port_in_use"
        # A refused start is not a run, so the same one can be tried again.
        assert (await bench.supervisor.start(start))["state"] == "STARTING"

    play(scenario)


def test_nothing_starts_during_shutdown(play: RunScenario) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        await bench.supervisor.close()
        assert bench.status()["state"] == "STOPPED"
        body = await refused(bench.supervisor.start(start_request(2)))
        assert body["code"] == "shutting_down"

    play(scenario)


def test_folders_are_removed(play: RunScenario, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        await bench.supervisor.stop(1, 1)
        assert not bench.engine.folders[0].exists()

        def refuse(start: Start, folder: Path) -> list[str]:
            bench.engine.folders.append(folder)
            raise Refused(422, "bad_labels", "no")

        monkeypatch.setattr(bench.engine, "prepare", refuse)
        assert (await refused(bench.supervisor.start(start_request(run_id=2))))["status"] == 422
        assert not bench.engine.folders[1].exists()

    play(scenario)


def test_noise_is_limited_and_masked(
    play: RunScenario, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    from nightglass_runtime.logs import JsonFormatter

    caplog.set_level(logging.INFO)

    async def scenario(bench: Bench) -> None:
        await bench.supervisor.start(start_request())
        await bench.wait_for("RUNNING")
        await bench.supervisor.stop(1, 1)

    play(scenario, "noise")
    lines = [r for r in caplog.records if r.getMessage().startswith("worker: ")]
    assert len(lines) == MAX_LOG_LINES
    text = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    assert "is not a report" in text
    assert PASSWORD not in text


def test_port_probe_uses_all_addresses() -> None:
    with socket.socket() as other:
        other.bind(("", 0))
        other.listen()
        assert not supervisor_module.port_is_free(other.getsockname()[1])
