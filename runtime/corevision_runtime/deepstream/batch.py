"""How many pictures go into one request to Triton."""

import subprocess
import sys
import threading
import time
from collections.abc import Callable

from corevision_runtime.contract import Model

PROGRAM = ("/app/ng_model_limit",)  # native/model_limit.cpp
TIMEOUT = 5.0  # seconds; it gives up by itself after 4
# With the last question this is over after 19 s at most. The worker has 30 s to start, and the rest
# of them is for loading, nvinferserver and the end.
WAIT = 14.0
PAUSE = 1.0


class NoAnswer(Exception):
    """Triton does not tell the limit. The text says why."""


class TooLarge(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"more than {limit}")
        self.limit = limit


def ask(triton_url: str, model: Model) -> int:
    """How many pictures Triton takes for this model in one request. Raises NoAnswer."""
    command = (*PROGRAM, triton_url, model.triton_model_name, model.triton_model_version)
    try:
        answer = subprocess.run(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,  # ours brings the orders of the supervisor
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
        )
        if answer.returncode == 0:
            return int(answer.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise NoAnswer(f"{type(e).__name__}: {e}") from None
    raise NoAnswer(answer.stderr.strip())


def choose(
    batch_size: int | None, cameras: int, limit: Callable[[], int], ended: threading.Event
) -> int:
    """`batch_size` is that of the pipeline: None for one picture of each camera, or as many as the
    model takes. Triton may still be starting, so this can wait for it, until `ended` is set.

    Raises TooLarge.
    """
    if batch_size is None and cameras == 1:
        return 1
    end = time.monotonic() + WAIT
    logged = set()
    while True:
        try:
            most = limit()
        except NoAnswer as e:
            reason = str(e)
        else:
            if batch_size is None:
                return min(cameras, most)
            if batch_size > most:
                raise TooLarge(most)
            return batch_size
        if reason not in logged:
            logged.add(reason)
            sys.stderr.write(f"cannot ask Triton for the largest batch: {reason}\n")
        if batch_size is not None:
            return batch_size  # nvinferserver will find out if it is too large
        # It answered, and waiting does not bring the model.
        unknown = "unknown model" in reason and reason.endswith("is not found")
        if unknown or time.monotonic() + PAUSE > end or ended.wait(PAUSE):
            break
    if not ended.is_set():
        sys.stderr.write(
            "WARNING: Triton did not say how many pictures the model takes, so each request has "
            "only one. Start the pipeline again to use more.\n"
        )
    return 1
