"""What a model can detect. Only the video runtime reads the labels files, so it is asked."""

import threading
import time
from collections.abc import Iterable

from app.infrastructure.runtime_client import RuntimeClient, RuntimeFailed, RuntimeUnavailable
from app.services.live import Live

LONGEST_WAIT = 2  # seconds; after that, no further file is asked for
KEEP_SECONDS = 30
RETRY_SECONDS = 5  # when the names are not known

Classes = list[str] | None


class ClassNames:
    """Never fails and never waits long: names that are not known in time are None."""

    def __init__(self, runtime: RuntimeClient, live: Live) -> None:
        self._runtime = runtime
        self._live = live
        self._asking = threading.Lock()  # one request asks, the others then find its answers
        self._known: dict[str | None, tuple[float, Classes]] = {}  # until when, by file
        self._away_until = 0.0

    def of(self, files: Iterable[str | None]) -> dict[str | None, Classes]:
        """By labels file. Do not hold a database connection meanwhile."""
        wanted = set(files)
        deadline = time.monotonic() + LONGEST_WAIT
        if self._missing(wanted) and self._asking.acquire(timeout=LONGEST_WAIT):
            try:
                self._ask(self._missing(wanted), deadline)
            finally:
                self._asking.release()
        now = time.monotonic()
        known = self._known
        return {f: known[f][1] if f in known and known[f][0] > now else None for f in wanted}

    def known(self, file: str | None) -> Classes:
        """Without asking."""
        until, classes = self._known.get(file, (0, None))
        return classes if until > time.monotonic() else None

    def _missing(self, files: set[str | None]) -> list[str | None]:
        now = time.monotonic()
        return [f for f in files if f not in self._known or self._known[f][0] <= now]

    def _ask(self, files: list[str | None], deadline: float) -> None:
        for file in files:
            now = time.monotonic()
            if now >= deadline or now < self._away_until or not self._live.runtime_answers:
                return
            classes: Classes = None
            try:
                classes = self._runtime.labels(file)
            except RuntimeUnavailable:
                self._away_until = time.monotonic() + RETRY_SECONDS
                return
            except RuntimeFailed:
                pass  # the file is not there or not usable; starting a pipeline says why
            keep = RETRY_SECONDS if classes is None else KEEP_SECONDS
            self._known[file] = (time.monotonic() + keep, classes)
