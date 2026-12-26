import asyncio
import json
import logging

import pytest

from nightglass_runtime.reports import Message, Outbox, send_reports


def test_a_full_outbox_drops_the_oldest() -> None:
    outbox = Outbox(size=3)
    for i in range(5):
        outbox.add({"n": i})
    assert outbox.dropped == 2
    assert outbox.take(2) == [{"n": 2}, {"n": 3}]
    assert outbox.take() == [{"n": 4}]
    assert outbox.take() == []


def send(outbox: Outbox, answers: list[Exception | None]) -> list[list[Message]]:
    """Send until every answer was given once."""
    bodies: list[list[Message]] = []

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
