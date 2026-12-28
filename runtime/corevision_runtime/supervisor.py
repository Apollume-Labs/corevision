"""Decides which runs exist. The rules for `run_id` are in docs/adr/0003."""

import asyncio
import os
import shutil
import socket
import uuid
from collections import defaultdict

from corevision_runtime.contract import Refused, Start
from corevision_runtime.engine import Engine
from corevision_runtime.reports import Outbox
from corevision_runtime.run import Limits, Run, new_folder


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        if os.name == "posix":
            # Do not mistake connections that are just closing for a server.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("", port))
        except OSError:
            return False
    return True


class Supervisor:
    def __init__(self, engine: Engine, outbox: Outbox, limits: Limits | None = None) -> None:
        self.engine, self.outbox = engine, outbox
        self.instance = str(uuid.uuid4())
        self._limits = limits or Limits()
        self._runs: dict[int, Run] = {}  # the latest run of each pipeline, also when it has ended
        # The highest run that was asked for, also when its start was refused.
        self._newest: dict[int, int] = {}
        # The highest run that was stopped, also before its start arrived.
        self._stopped: dict[int, int] = {}
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._closing = False

    def list(self) -> list[dict[str, object]]:
        return [run.status() for run in self._runs.values()]

    async def start(self, start: Start) -> dict[str, object]:
        # One start at a time per pipeline: ending an older run takes a while.
        async with self._locks[start.pipeline_id]:
            old = self._runs.get(start.pipeline_id)
            if old and old.run_id == start.run_id:
                return old.status()
            self._check_not_stopped(start)
            self._newest[start.pipeline_id] = start.run_id
            if old:
                await old.stop()
                self._check_not_stopped(start)  # a stop may have come in meanwhile
            return self._launch(start).status()

    def _check_not_stopped(self, start: Start) -> None:
        if self._closing:
            raise Refused(503, "shutting_down", "The video runtime is shutting down.")
        newest = self._newest.get(start.pipeline_id, 0)
        stopped = self._stopped.get(start.pipeline_id, 0)
        if start.run_id < newest or start.run_id <= stopped:
            raise Refused(
                409,
                "run_stopped",
                "This run was already stopped or replaced by a newer one.",
                {"run_id": max(newest, stopped)},
            )

    def _launch(self, start: Start) -> Run:
        """Does not wait for anything, so nothing can change between the checks and the launch."""
        port = start.settings.output_rtsp_port
        taken = any(run.active and run.port == port for run in self._runs.values())
        if taken or not port_is_free(port):
            raise Refused(409, "port_in_use", f"Port {port} is already in use.")
        folder = new_folder(start)
        try:
            command = self.engine.prepare(start, folder)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        run = Run(start, command, folder, self.outbox, self._limits)
        self._runs[start.pipeline_id] = run
        return run

    async def stop(self, pipeline_id: int, run_id: int) -> dict[str, object]:
        run = self._runs.get(pipeline_id)
        if run and run.run_id == run_id:
            await run.stop()
            return run.status()
        # Its start may still be on the way.
        self._stopped[pipeline_id] = max(run_id, self._stopped.get(pipeline_id, 0))
        return {"pipeline_id": pipeline_id, "run_id": run_id, "state": "STOPPED"}

    def display(
        self, pipeline_id: int, run_id: int, changes: dict[str, object]
    ) -> dict[str, object]:
        run = self._runs.get(pipeline_id)
        if run is None or run.run_id != run_id:
            raise Refused(409, "not_running", "This run is not running.")
        run.set_display(changes)
        return run.status()

    async def close(self) -> None:
        self._closing = True
        await asyncio.gather(*(run.stop() for run in self._runs.values()), return_exceptions=True)
