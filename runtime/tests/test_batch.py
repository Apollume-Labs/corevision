"""How many pictures go into one request to Triton."""

import sys
import threading
import time
from collections.abc import Callable

import pytest

from nightglass_runtime.deepstream import batch
from tests.conftest import start_request


def answers(*given: int | str) -> tuple[Callable[[], int], list[float]]:
    """A Triton that gives these answers, the last one for ever. A text is a reason for none."""
    asked: list[float] = []

    def ask() -> int:
        answer = given[min(len(asked), len(given) - 1)]
        asked.append(time.monotonic())
        if isinstance(answer, str):
            raise batch.NoAnswer(answer)
        return answer

    return ask, asked


def choose(
    ask: Callable[[], int],
    cameras: int = 9,
    batch_size: int | None = None,
    ended: threading.Event | None = None,
) -> int:
    return batch.choose(batch_size, cameras, ask, ended or threading.Event())


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch, "PAUSE", 0.01)
    monkeypatch.setattr(batch, "WAIT", 0.3)


@pytest.mark.parametrize(
    ("cameras", "batch_size", "limit", "expected"),
    [
        (4, None, 8, 4),
        (9, None, 8, 8),
        (9, None, 1, 1),
        (9, None, 16, 9),
        (9, 3, 8, 3),
        (2, 8, 8, 8),
    ],
)
def test_the_batch_size(
    capfd: pytest.CaptureFixture[str],
    cameras: int,
    batch_size: int | None,
    limit: int,
    expected: int,
) -> None:
    assert choose(answers(limit)[0], cameras, batch_size) == expected
    assert capfd.readouterr().err == ""


def test_triton_answers_after_a_while(capfd: pytest.CaptureFixture[str]) -> None:
    """It is starting: one picture at a time for the whole run would be a waste."""
    ask, asked = answers("Connection refused", "Connection refused", "Deadline Exceeded", 8)
    assert choose(ask) == 8
    assert len(asked) == 4
    # Each reason once, and no warning.
    assert capfd.readouterr().err.splitlines() == [
        "cannot ask Triton for the largest batch: Connection refused",
        "cannot ask Triton for the largest batch: Deadline Exceeded",
    ]


def test_triton_stays_away(capfd: pytest.CaptureFixture[str]) -> None:
    ask, asked = answers("Connection refused")
    began = time.monotonic()
    assert choose(ask) == 1
    assert 0.2 <= time.monotonic() - began < 5
    assert len(asked) > 2
    assert capfd.readouterr().err.splitlines() == [
        "cannot ask Triton for the largest batch: Connection refused",
        "WARNING: Triton did not say how many pictures the model takes, so each request has only "
        "one. Start the pipeline again to use more.",
    ]


def test_one_camera_needs_no_warning(capfd: pytest.CaptureFixture[str]) -> None:
    ask, asked = answers("Connection refused")
    assert choose(ask, cameras=1) == 1
    assert asked == []
    assert capfd.readouterr().err == ""


def test_a_model_that_triton_does_not_have() -> None:
    """Waiting would only delay the error."""
    ask, asked = answers("Request for unknown model: 'x' version 1 is not found")
    assert choose(ask) == 1
    assert len(asked) == 1


def test_a_model_that_is_still_loading() -> None:
    ask, _ = answers("Request for unknown model: 'x' version 1 is not at ready state", 8)
    assert choose(ask) == 8


def test_a_batch_size_of_the_user_does_not_wait() -> None:
    ask, asked = answers("Connection refused")
    assert choose(ask, batch_size=3) == 3
    assert len(asked) == 1


def test_a_batch_size_above_the_limit() -> None:
    with pytest.raises(batch.TooLarge) as error:
        choose(answers(8)[0], batch_size=12)
    assert error.value.limit == 8


def test_the_stop_order_ends_the_waiting(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(batch, "PAUSE", 30.0)
    monkeypatch.setattr(batch, "WAIT", 60.0)
    ended = threading.Event()
    timer = threading.Timer(0.2, ended.set)
    timer.start()
    began = time.monotonic()
    choose(answers("Connection refused")[0], ended=ended)
    timer.join()
    assert time.monotonic() - began < 5
    assert "WARNING" not in capfd.readouterr().err


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ("import sys; print(8 if sys.argv[1:] == ['triton:8001', 'yolox_s', '1'] else 0)", 8),
        ("import sys; sys.stdin.read(); print(4)", 4),  # it must not get the worker's orders
        ("import sys; sys.exit('unknown model')", "unknown model"),
        ("print('eight')", "ValueError"),
        ("import time; time.sleep(60)", "TimeoutExpired"),
    ],
)
def test_asking_triton(monkeypatch: pytest.MonkeyPatch, program: str, expected: int | str) -> None:
    monkeypatch.setattr(batch, "PROGRAM", (sys.executable, "-c", program))
    monkeypatch.setattr(batch, "TIMEOUT", 2.0)
    model = start_request().model
    if isinstance(expected, int):
        assert batch.ask("triton:8001", model) == expected
    else:
        with pytest.raises(batch.NoAnswer, match=expected):
            batch.ask("triton:8001", model)


def test_a_missing_program(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch, "PROGRAM", ("no-such-program-here",))
    with pytest.raises(batch.NoAnswer):
        batch.ask("triton:8001", start_request().model)
