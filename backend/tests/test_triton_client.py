"""Without a server: every call ends quickly with an answer the API can use."""

import time

import pytest

from app.core.errors import Unavailable
from app.infrastructure.triton_client import TritonClient
from app.models.model import ModelStatus


def test_unreachable() -> None:
    client = TritonClient("127.0.0.1:1", 1)
    started = time.monotonic()
    assert client.is_live() is False
    assert client.model_status("detector", "1") is ModelStatus.ERROR
    with pytest.raises(Unavailable):
        client.server_info()
    with pytest.raises(Unavailable):
        client.model_names()
    assert time.monotonic() - started < 5
