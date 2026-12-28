import time
from types import SimpleNamespace
from typing import Any

import pytest
from tritonclient.utils import InferenceServerException

from app.core.errors import Unavailable
from app.infrastructure.triton_client import TritonClient
from app.models.model import ModelStatus


def test_unreachable_server_is_reported_quickly() -> None:
    client = TritonClient("127.0.0.1:1", 1)
    started = time.monotonic()
    assert client.is_live() is False
    with pytest.raises(Unavailable):
        client.server_info()
    with pytest.raises(Unavailable):
        client.model_statuses()
    assert time.monotonic() - started < 5


def test_model_statuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """The answer is that of Triton 25.12 with one good and one broken model."""

    class Connection:
        def __init__(self, *_: Any, **__: Any) -> None: ...

        def get_model_repository_index(self, **_: Any) -> Any:
            return SimpleNamespace(
                models=[
                    SimpleNamespace(name="broken", version="1", state="UNAVAILABLE"),
                    SimpleNamespace(name="good", version="1", state="READY"),
                ]
            )

    monkeypatch.setattr("app.infrastructure.triton_client.InferenceServerClient", Connection)
    assert TritonClient("triton:8001", 1).model_statuses() == {
        ("broken", "1"): ModelStatus.ERROR,
        ("good", "1"): ModelStatus.AVAILABLE,
    }


def test_class_count(monkeypatch: pytest.MonkeyPatch) -> None:
    shapes: list[list[int]] = [[]]

    class Connection:
        def __init__(self, *_: Any, **__: Any) -> None: ...

        def get_model_metadata(self, name: str, version: str, **_: Any) -> Any:
            assert (name, version) == ("detector", "2")
            return SimpleNamespace(outputs=[SimpleNamespace(shape=shape) for shape in shapes])

    monkeypatch.setattr("app.infrastructure.triton_client.InferenceServerClient", Connection)
    client = TritonClient("triton:8001", 1)
    for answer, count in (
        ([[-1, 8400, 85]], 80),
        ([[1, 8400, 6]], 1),
        ([[-1, 8400, -1]], None),
        ([[1, 5]], None),
        ([[]], None),
        ([[1, 8400, 85], [1, 4]], None),
        ([], None),
    ):
        shapes[:] = answer
        assert client.class_count("detector", "2") == count


def test_a_failed_connection_is_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """gRPC can take two minutes to retry an old connection; a new one works at once."""
    made: list[object] = []

    class Connection:
        def __init__(self, *_: Any, **__: Any) -> None:
            made.append(self)

        def is_server_live(self, **_: Any) -> bool:
            if len(made) == 1:
                raise InferenceServerException("down")
            return True

    monkeypatch.setattr("app.infrastructure.triton_client.InferenceServerClient", Connection)
    client = TritonClient("triton:8001", 1)
    assert client.is_live() is False
    assert client.is_live() is True
    assert client.is_live() is True
    assert len(made) == 2
