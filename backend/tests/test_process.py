"""The real program, started like in the container."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from app.core.config import Settings
from app.infrastructure.database import make_engine
from app.services.login import Login

# `python -m app`, on this computer only and on ports that are free.
START = """
import runpy, socket, sys
create, ports = socket.create_server, dict(zip((8000, 8001), map(int, sys.argv[1:])))
socket.create_server = lambda address: create(("127.0.0.1", ports[address[1]]))
runpy.run_module("app", run_name="__main__")
"""


def start(ports: list[int], **env: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", START, *map(str, ports)],
        cwd=Path(__file__).parent.parent,
        env=os.environ | {"RUNTIME_URL": "http://127.0.0.1:1", "TRITON_HOST": "127.0.0.1"} | env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def free_ports() -> list[int]:
    with socket.create_server(("127.0.0.1", 0)) as a, socket.create_server(("127.0.0.1", 0)) as b:
        return [a.getsockname()[1], b.getsockname()[1]]


def entries(output: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in output.splitlines()]


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_everything_is_logged_as_json_without_websocket_addresses(
    settings: Settings, level: str
) -> None:
    engine = make_engine(settings)
    token = Login(engine).add_token("test", "read", None)[1]
    engine.dispose()
    login = {"Authorization": f"Bearer {token}"}
    ports = free_ports()
    process = start(ports, LOG_LEVEL=level)
    try:
        address = f"ws://127.0.0.1:{ports[0]}/ws/pipelines/999/events?token=S3cretX"
        deadline = time.monotonic() + 30
        while True:
            try:
                with (
                    connect(address, additional_headers=login) as client,
                    pytest.raises(Exception, match="does not exist"),
                ):
                    client.recv()
                break
            except ConnectionRefusedError:
                assert time.monotonic() < deadline
                time.sleep(0.2)
        with pytest.raises(InvalidStatus):
            connect(address, origin="http://evil.example")  # type: ignore[arg-type]
    finally:
        process.terminate()
        output, _ = process.communicate(timeout=20)
    assert "S3cretX" not in output
    assert token not in output
    messages = [entry["message"] for entry in entries(output)]
    assert "Listening on port 8000" in messages


def test_a_failed_start_is_logged(settings: Settings) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        process = start([taken.getsockname()[1], free_ports()[0]])
        output, _ = process.communicate(timeout=30)
    assert process.returncode == 1
    assert entries(output)[-1]["level"] == "ERROR"
    assert "port 8000" in entries(output)[-1]["message"]
