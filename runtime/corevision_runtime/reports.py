"""Sends messages to the backend. Best effort: the backend also asks for the state itself."""

import asyncio
import json
import logging
import urllib.request
from collections import deque
from collections.abc import Callable

log = logging.getLogger(__name__)

MAX_WAITING = 5000
MAX_WAITING_BYTES = 32 * 1024 * 1024
MAX_PER_REQUEST = 500
MAX_REQUEST_BYTES = 2 * 1024 * 1024  # the backend relies on this one, see docs/adr/0003
TIMEOUT = 2.0


class Outbox:
    """Messages waiting for the backend. When it is full, the oldest ones go.

    Each is turned into JSON when it comes in, so that a request is only put together from parts:
    encoding hundreds of messages at once would hold up everything else.
    """

    def __init__(self, count: int = MAX_WAITING, size: int = MAX_WAITING_BYTES) -> None:
        self._count, self._size = count, size
        self._waiting: deque[bytes] = deque()
        self._bytes = 0
        self.dropped = 0

    def __len__(self) -> int:
        return len(self._waiting)

    def add(self, message: dict[str, object]) -> None:
        data = json.dumps(message, separators=(",", ":")).encode()
        if len(data) > MAX_REQUEST_BYTES - 1000:
            self.dropped += 1
            return
        self._waiting.append(data)
        self._bytes += len(data)
        while len(self._waiting) > self._count or self._bytes > self._size:
            self._bytes -= len(self._waiting.popleft())
            self.dropped += 1

    def take(self, instance: str) -> bytes | None:
        """The body of the next request."""
        head = f'{{"runtime_instance":"{instance}","messages":['.encode()
        parts: list[bytes] = []
        size = len(head) + 2
        while self._waiting and len(parts) < MAX_PER_REQUEST:
            size += len(self._waiting[0]) + 1
            if size > MAX_REQUEST_BYTES:
                break
            parts.append(self._waiting.popleft())
            self._bytes -= len(parts[-1])
        return head + b",".join(parts) + b"]}" if parts else None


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
        if (body := outbox.take(instance)) is None:
            continue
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
