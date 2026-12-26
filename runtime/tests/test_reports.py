import asyncio
import json
import logging
from typing import Any

import pytest

from nightglass_runtime.reports import MAX_REQUEST_BYTES, Outbox, send_reports
from tests.conftest import waiting


def test_a_full_outbox_drops_the_oldest() -> None:
    outbox = Outbox(count=3)
    for i in range(5):
        outbox.add({"n": i})
    assert outbox.dropped == 2
    assert waiting(outbox) == [{"n": 2}, {"n": 3}, {"n": 4}]
    assert outbox.take("abc") is None


def test_an_outbox_is_also_full_by_size() -> None:
    outbox = Outbox(size=1000)
    for i in range(50):
        outbox.add({"n": i, "text": "x" * 80})
    kept = len(outbox)
    assert 5 < kept < 12
    assert outbox.dropped == 50 - kept
    assert waiting(outbox)[-1]["n"] == 49
    outbox.add({"n": 50})  # taking messages made room again
    assert (len(outbox), outbox.dropped) == (1, 50 - kept)


def test_requests_have_a_largest_size() -> None:
    outbox = Outbox()
    for i in range(30):
        outbox.add({"n": i, "text": "x" * 200_000})
    outbox.add({"text": "x" * MAX_REQUEST_BYTES})  # would never fit
    assert outbox.dropped == 1
    sizes = []
    while body := outbox.take("abc"):
        sizes.append(len(body))
        assert json.loads(body)["runtime_instance"] == "abc"
    assert len(sizes) == 3
    assert max(sizes) <= MAX_REQUEST_BYTES


def send(outbox: Outbox, answers: list[Exception | None]) -> list[list[dict[str, Any]]]:
    """Send until every answer was given once."""
    bodies: list[list[dict[str, Any]]] = []

    async def main() -> None:
        done = asyncio.Event()
        loop = asyncio.get_running_loop()

        def post(body: bytes) -> None:
            content = json.loads(body)
            assert content["runtime_instance"] == "abc"
            bodies.append(content["messages"])
            answer = answers.pop(0)
            if not answers:
                loop.call_soon_threadsafe(done.set)
            if answer:
                raise answer

        task = asyncio.create_task(send_reports(outbox, "abc", post, 0.001, 0.001))
        async with asyncio.timeout(10):
            await done.wait()
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(main())
    return bodies


def test_messages_are_sent_in_order_and_in_parts() -> None:
    outbox = Outbox()
    for i in range(1200):
        outbox.add({"n": i})
    bodies = send(outbox, [None, None, None])
    assert [len(messages) for messages in bodies] == [500, 500, 200]
    assert [m["n"] for messages in bodies for m in messages] == list(range(1200))


def test_a_failed_request_is_not_repeated(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    outbox = Outbox()
    for i in range(1500):
        outbox.add({"n": i})
    bodies = send(outbox, [OSError("refused"), ValueError("odd answer"), None])
    assert [messages[0]["n"] for messages in bodies] == [0, 500, 1000]
    # One line when it breaks and one when it works again, not one per request.
    assert len(caplog.records) == 2
