import time
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import Unavailable
from app.infrastructure.triton_client import TritonClient
from app.models.model import ModelStatus


def test_unreachable_server_is_reported_quickly() -> None:
    client = TritonClient("127.0.0.1:1", 1)
    started = time.monotonic()
    assert client.is_live() is False
    assert client.model_status("detector", "1") is ModelStatus.ERROR
    with pytest.raises(Unavailable):
        client.server_info()
    with pytest.raises(Unavailable):
        client.model_names()
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    ("name", "version", "status"),
    [
        ("good", "1", ModelStatus.AVAILABLE),
        ("broken", "1", ModelStatus.ERROR),
        ("broken", "2", ModelStatus.MISSING),
        ("gone", "1", ModelStatus.MISSING),
    ],
)
def test_model_status(
    monkeypatch: pytest.MonkeyPatch, name: str, version: str, status: ModelStatus
) -> None:
    """The answers are those of Triton 25.12 with one good and one broken model."""

    class Answers:
        def is_model_ready(self, name: str, version: str, **_: Any) -> bool:
            return (name, version) == ("good", "1")

        def get_model_repository_index(self, **_: Any) -> Any:
            return SimpleNamespace(
                models=[
                    SimpleNamespace(name="broken", version="1", state="UNAVAILABLE"),
                    SimpleNamespace(name="good", version="1", state="READY"),
                ]
            )

    client = TritonClient("127.0.0.1:1", 1)
    monkeypatch.setattr(client, "_client", Answers())
    assert client.model_status(name, version) is status
