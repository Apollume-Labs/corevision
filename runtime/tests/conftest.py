import asyncio
import json
import os
import socket
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from corevision_runtime.contract import Start
from corevision_runtime.labels import read_labels
from corevision_runtime.reports import Outbox
from corevision_runtime.run import Limits
from corevision_runtime.supervisor import Supervisor

PASSWORD = "S3cretX"
FAKE_WORKER = str(Path(__file__).parent / "fake_worker.py")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def request(pipeline_id: int = 1, run_id: int = 1, **changes: Any) -> dict[str, Any]:
    settings = {
        "batch_size": 1,
        "infer_interval": 0,
        "threshold": 0.5,
        "tracker_enabled": True,
        "output_rtsp_port": changes.pop("port", None) or free_port(),
        "width": 1280,
        "height": 720,
    }
    return {
        "pipeline_id": pipeline_id,
        "run_id": run_id,
        "model": {"triton_model_name": "yolox_s", "triton_model_version": "1"},
        "cameras": [{"id": 3, "rtsp_url": f"rtsp://user:{PASSWORD}@192.168.1.20/s"}],
        "settings": settings,
    } | changes


def start_request(pipeline_id: int = 1, run_id: int = 1, **changes: Any) -> Start:
    return Start.model_validate(request(pipeline_id, run_id, **changes))


@dataclass
class FakeEngine:
    behaviour: str = "normal"
    name: str = "fake"
    folders: list[Path] = field(default_factory=list)

    labels: Path = Path("missing")

    def classes(self, labels_file: str | None) -> list[str]:
        return read_labels(labels_file, self.labels)

    def prepare(self, start: Start, folder: Path) -> list[str]:
        self.folders.append(folder)
        # Not the program of a virtual environment: on Windows that is only a launcher, which keeps
        # the streams open when the worker closes them.
        python = getattr(sys, "_base_executable", sys.executable)
        return [python, FAKE_WORKER, self.behaviour]


@dataclass
class Bench:
    supervisor: Supervisor
    engine: FakeEngine
    outbox: Outbox

    def status(self, pipeline_id: int = 1) -> dict[str, Any]:
        return next(s for s in self.supervisor.list() if s["pipeline_id"] == pipeline_id)

    async def wait_for(self, state: str, pipeline_id: int = 1) -> dict[str, Any]:
        async with asyncio.timeout(20):
            while self.status(pipeline_id)["state"] != state:
                await asyncio.sleep(0.01)
        return self.status(pipeline_id)


@asynccontextmanager
async def running_bench(behaviour: str, limits: Limits) -> AsyncIterator[Bench]:
    outbox, engine = Outbox(), FakeEngine(behaviour)
    bench = Bench(Supervisor(engine, outbox, limits), engine, outbox)
    try:
        yield bench
    finally:
        await bench.supervisor.close()


Scenario = Callable[[Bench], Coroutine[Any, Any, None]]
RunScenario = Callable[..., None]


@pytest.fixture
def play() -> RunScenario:
    """Runs a scenario against a supervisor with fake workers."""

    def run(scenario: Scenario, behaviour: str = "normal", limits: Limits | None = None) -> None:
        async def main() -> None:
            async with running_bench(behaviour, limits or Limits(stop=5)) as bench:
                await scenario(bench)

        asyncio.run(main())

    return run


def waiting(outbox: Outbox) -> list[dict[str, Any]]:
    """Takes all messages out of the outbox."""
    found: list[dict[str, Any]] = []
    while body := outbox.take("abc"):
        found += json.loads(body)["messages"]
    return found


async def refused(call: Awaitable[Any]) -> dict[str, object]:
    from corevision_runtime.contract import Refused

    with pytest.raises(Refused) as error:
        await call
    return error.value.body() | {"status": error.value.status}


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """With NG_NO_SKIPS=1, as in CI, a test that is left out is a failure."""
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if os.environ.get("NG_NO_SKIPS") == "1" and reporter and reporter.stats.get("skipped"):
        reporter.write_line("Tests were skipped, but NG_NO_SKIPS=1 is set.", red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
