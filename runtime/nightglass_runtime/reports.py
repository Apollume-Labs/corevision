"""Sends messages to the backend. Best effort: the backend also asks for the state itself."""

import asyncio
import json
import logging
import urllib.request
from collections import deque
from collections.abc import Callable

log = logging.getLogger(__name__)

Message = dict[str, object]
MAX_WAITING = 5000
MAX_PER_REQUEST = 500
TIMEOUT = 2.0


class Outbox:
    """Messages waiting for the backend. When it is full, the oldest ones go."""

    def __init__(self, size: int = MAX_WAITING) -> None:
        self._waiting: deque[Message] = deque(maxlen=size)
        self.dropped = 0

    def __len__(self) -> int:
        return len(self._waiting)

    def add(self, message: Message) -> None:
        if len(self._waiting) == self._waiting.maxlen:
            self.dropped += 1
        self._waiting.append(message)

    def take(self, limit: int = MAX_PER_REQUEST) -> list[Message]:
        return [self._waiting.popleft() for _ in range(min(len(self._waiting), limit))]


# No proxy and no redirects: reports go to the configured address or nowhere.
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def http_post(url: str) -> Callable[[bytes], None]:
    def post(body: bytes) -> None:
        # Settings checks that the address is http or https.
        request = urllib.request.Request(  # noqa: S310
            url, body, {"Content-Type": "application/json"}
        )
        _opener.open(request, timeout=TIMEOUT).close()

    return post


async def send_reports(
    outbox: Outbox,
    instance: str,
    post: Callable[[bytes], None],
    interval: float = 0.1,
    pause: float = 1.0,
) -> None:
    """Runs until cancelled. A request that failed is not repeated."""
    working = True
    while True:
        await asyncio.sleep(interval)
        if not (messages := outbox.take()):
            continue
        body = json.dumps({"runtime_instance": instance, "messages": messages}).encode()
        try:
            await asyncio.to_thread(post, body)
        except Exception as e:  # nothing a backend answers may end this loop
            if working:
                log.warning("The backend does not take reports: %s", e)
            working = False
            await asyncio.sleep(pause)
        else:
            if not working:
                log.info("The backend takes reports again, %d were dropped", outbox.dropped)
            working = True
