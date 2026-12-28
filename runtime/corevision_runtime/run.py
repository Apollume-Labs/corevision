"""One run of one pipeline: its process, its state and its last known numbers."""

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
import tempfile
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from corevision_runtime.contract import ACTIVE, Refused, Start, State
from corevision_runtime.redact import mask_credentials
from corevision_runtime.reports import Outbox

log = logging.getLogger(__name__)

MAX_REPORT = 2 * 1024 * 1024  # bytes in one line from the worker
CANNOT_END = "The video process cannot be ended. Restart the video runtime."
MAX_TEXT = 2000  # characters of a log line or an error
MAX_LINE = 32 * 1024  # bytes of a line of the log; a longer one is left out
TOO_LONG = b"(a line that was too long)\n"
MAX_STRANGE = 20  # warnings per run
MAX_LOG_LINES = 200  # per run; a broken stream can print thousands of lines a second


@dataclass(frozen=True)
class Limits:
    """Seconds."""

    stop: float = 8  # then the process is killed
    first_report: float = 45  # the first start after a boot loads all plugins
    report: float = 15  # a running worker reports every second
    killed: float = 5  # a killed process can be stuck in the GPU driver


class Run:
    def __init__(
        self, start: Start, command: list[str], folder: Path, outbox: Outbox, limits: Limits
    ) -> None:
        self.pipeline_id, self.run_id = start.pipeline_id, start.run_id
        self.port = start.settings.output_rtsp_port
        self.state: State = "STARTING"
        self.last_error: str | None = None
        self._threshold = start.settings.threshold
        # What the preview shows: from which score on, and the object that is followed.
        self._display: dict[str, object] = {"min_score": self._threshold, "follow": None}
        self.task: asyncio.Task[None]
        # The request holds camera passwords, so it is not kept.
        self._camera_ids = [camera.id for camera in start.cameras]
        self._outbox, self._limits = outbox, limits
        self._log = logging.LoggerAdapter(
            log, {"pipeline_id": self.pipeline_id, "run_id": self.run_id}
        )
        self._started_at: float | None = None
        self._stats: dict[str, object] = {}
        self._process: asyncio.subprocess.Process | None = None
        self._stopping = False
        self._strange = 0  # lines that are not reports
        self.task = asyncio.create_task(self._watch(command, folder, start.model_dump_json()))

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    def status(self) -> dict[str, object]:
        running = self.state == "RUNNING"
        known = self._stats.get("cameras")
        cameras: list[dict[str, object]] = (
            known
            if isinstance(known, list)
            else [
                {"camera_id": i, "online": False, "reason": None, "fps": 0.0, "frames_dropped": 0}
                for i in self._camera_ids
            ]
        )
        if not running:
            cameras = [camera | {"online": False, "fps": None} for camera in cameras]
        uptime = None
        if running and self._started_at is not None:
            uptime = int(time.monotonic() - self._started_at)
        return {
            "pipeline_id": self.pipeline_id,
            "run_id": self.run_id,
            "state": self.state,
            "last_error": self.last_error,
            "output_rtsp_port": self.port,
            "display_min_score": self._display["min_score"],
            "display_follow": self._display["follow"],
            "cameras": cameras,
            "metrics": {
                "avg_inference_latency_ms": (
                    self._stats.get("avg_inference_latency_ms") if running else None
                ),
                "frames_dropped": sum(int(str(c["frames_dropped"])) for c in cameras),
                "pipeline_uptime_seconds": uptime,
            },
        }

    def set_display(self, changes: dict[str, object]) -> None:
        """Changes what the preview marks: `min_score`, `follow` or both. Events stay complete."""
        stdin = self._process.stdin if self._process else None
        # A worker that does not read its orders is about to be found silent.
        full = stdin is not None and stdin.transport.get_write_buffer_size() > 64 * 1024
        if self.state != "RUNNING" or stdin is None or full:
            raise Refused(409, "not_running", "This run is not running.")
        min_score, follow = changes.get("min_score"), changes.get("follow")
        if isinstance(follow, dict) and follow["camera_id"] not in self._camera_ids:
            raise Refused(422, "invalid_request", "This run does not use the camera of follow.")
        if isinstance(min_score, float) and min_score < self._threshold:
            raise Refused(
                422,
                "invalid_request",
                f"min_score must not be below the threshold of the pipeline, {self._threshold:g}.",
            )
        self._display |= changes
        stdin.write(json.dumps({"type": "display", **self._display}).encode() + b"\n")
        self._report_status()

    async def stop(self) -> None:
        """Returns once the process is gone. Can be called again while it is at work.

        Raises Refused if the process cannot be ended.
        """
        if not self.active:
            return
        if not self._stopping:
            self._stopping = True
            self._set_state("STOPPING")
            self._ask_to_end()
        done, _ = await asyncio.wait({self.task}, timeout=self._limits.stop)
        if not done:
            self._log.warning("The video process did not end in time and is killed")
            self._kill()
            done, _ = await asyncio.wait({self.task}, timeout=self._limits.killed)
        if not done or self._is_left():
            if self.state != "ERROR":
                self.last_error = CANNOT_END
                self._set_state("ERROR")
            raise Refused(500, "stop_failed", CANNOT_END)

    def _is_left(self) -> bool:
        return self._process is not None and self._process.returncode is None

    def _set_state(self, state: State) -> None:
        self.state = state
        self._log.info("Pipeline is %s%s", state, f": {self.last_error}" if self.last_error else "")
        self._report_status()

    def _report_status(self) -> None:
        self._outbox.add({"type": "status", "status": self.status()})

    def _ask_to_end(self) -> None:
        if self._process and self._process.stdin:
            self._process.stdin.close()

    def _kill(self) -> None:
        process = self._process
        if process is None or process.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)  # it leads its own group
            else:
                process.kill()

    async def _watch(self, command: list[str], folder: Path, request: str) -> None:
        """The state must never stay active without a process, whatever happens here."""
        try:
            code = await self._work(command, request)
            error = f"The video process ended unexpectedly (code {code})."
            if code < 0:
                error = (
                    f"The video process crashed (signal {-code}). A damaged camera stream can "
                    "cause this. Start the pipeline again."
                )
        except Exception as e:
            self._log.exception("The video process could not be run")
            error = f"The video process could not run ({type(e).__name__})."
        finally:
            self._kill()
            shutil.rmtree(folder, ignore_errors=True)
        if self._is_left():
            self.last_error = CANNOT_END
            self._set_state("ERROR")
        elif self._stopping:
            self._set_state("STOPPED")
        else:
            self.last_error = self.last_error or error
            self._set_state("ERROR")

    async def _work(self, command: list[str], request: str) -> int:
        self._process = process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=MAX_REPORT,
            start_new_session=True,
        )
        assert process.stdin and process.stdout and process.stderr  # noqa: S101
        logs = asyncio.create_task(self._copy_log(process.stderr))
        try:
            # Over stdin, because files and command lines can be read by others.
            process.stdin.write(request.encode() + b"\n")
            if self._stopping:
                process.stdin.close()
            await self._read_reports(process.stdout)
            # It has closed its output, so it is ending. Do not wait for ever for that.
            await asyncio.wait(
                {ended := asyncio.create_task(process.wait())}, timeout=self._limits.killed
            )
            self._kill()
            async with asyncio.timeout(self._limits.killed):
                return await ended
        finally:
            self._kill()
            await asyncio.wait({logs}, timeout=1)
            logs.cancel()

    async def _read_reports(self, stdout: asyncio.StreamReader) -> None:
        limit = self._limits.first_report
        while True:
            try:
                line = await asyncio.wait_for(read_line(stdout), limit)
            except TimeoutError:
                if self._stopping:
                    return  # stop() is counting too
                self.last_error = "The video process stopped responding."
                self._kill()
                return
            if not line:
                return
            limit = self._limits.report
            try:
                self._on_report(json.loads(line))
            except (ValueError, KeyError, TypeError):
                self._strange += 1
                if self._strange <= MAX_STRANGE:
                    self._log.warning("The video process sent a line that is not a report")

    def _on_report(self, report: dict[str, object]) -> None:
        kind = report["type"]
        if kind == "error":
            self.last_error = mask_credentials(str(report["error"]))[:MAX_TEXT]
        elif self._stopping:
            return
        elif kind == "events":
            events = report["events"]
            if isinstance(events, list):
                for event in events:
                    self._outbox.add({"type": "detections", "run_id": self.run_id, "event": event})
        elif kind == "stats":
            self._stats = report
            self._report_status()
        elif kind == "started" and self.state == "STARTING":
            self._started_at = time.monotonic()
            self._set_state("RUNNING")

    async def _copy_log(self, stderr: asyncio.StreamReader) -> None:
        """Logs the first lines, and the last ones if the process fails."""
        last: deque[str] = deque(maxlen=20)
        count = 0
        while line := await read_line(stderr):
            # Masked before it is cut: half an address may not be recognised as one.
            line = line if len(line) <= MAX_LINE else TOO_LONG
            text = mask_credentials(line.decode(errors="replace").rstrip())[:MAX_TEXT]
            count += 1
            if count <= MAX_LOG_LINES:
                level = logging.WARNING if text.startswith("WARNING: ") else logging.INFO
                self._log.log(level, "worker: %s", text)
            else:
                last.append(text)
        if last and not self._stopping:
            self._log.warning("worker, last of %d lines:\n%s", count, "\n".join(last))


async def read_line(stream: asyncio.StreamReader) -> bytes:
    """The next line, or nothing at the end. Of a line above the limit only a remark is left."""
    too_long = False
    while True:
        try:
            line = await stream.readuntil(b"\n")
        except asyncio.IncompleteReadError as e:
            line = e.partial
        except asyncio.LimitOverrunError as e:
            await stream.readexactly(e.consumed)
            too_long = True
            continue
        # The rest of a long line can start in the middle of an address, so it is dropped too.
        return TOO_LONG if too_long else line


def new_folder(start: Start) -> Path:
    return Path(tempfile.mkdtemp(prefix=f"pipeline-{start.pipeline_id}-{start.run_id}-"))
