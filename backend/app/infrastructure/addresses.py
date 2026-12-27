"""Which computers a name leads to, and which of them are part of Nightglass."""

import socket
import threading
import time
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Protocol

Address = IPv4Address | IPv6Address


class TooEarly(Exception):
    """Our own services are not known yet, so this could be the address of one."""


class TooManyLookUps(Exception):
    pass


class OwnServices:
    """The services of the stack itself, which nobody outside may make the backend contact."""

    def __init__(self, hosts: tuple[str, ...]) -> None:
        self._services = {host.lower(): _Service(host) for host in hosts}
        for service in self._services.values():
            service.refresh()  # so that the answers are there for the first question

    def has_name(self, host: str) -> bool:
        return host.lower().rstrip(".") in self._services

    def has(self, address: Address, deadline: float) -> bool:
        """Raises TooEarly as long as nobody can know."""
        # Ask for all at once, then wait: names that do not exist can take long.
        services = self._services.values()
        for service in services:
            service.refresh()
        until = min(deadline, time.monotonic() + 1)
        known = [s.addresses(until if s.was_found_out else deadline) for s in services]
        if any(address in addresses for addresses in known if addresses is not None):
            return True
        if None in known:
            raise TooEarly
        return False


class _Service:
    """The addresses of one of our own services, looked up again when older than 30 s."""

    def __init__(self, host: str) -> None:
        self._host = host
        self._lock = threading.Lock()
        self._known: list[Address] | None = None  # None: never answered yet
        self._expires = 0.0
        self._answered = threading.Event()
        self._answered.set()

    @property
    def was_found_out(self) -> bool:
        """Also true when the answer was that the service does not exist."""
        return self._known is not None

    def refresh(self) -> None:
        with self._lock:
            if self._answered.is_set() and time.monotonic() >= self._expires:
                self._answered.clear()
                try:
                    threading.Thread(target=self._run, daemon=True).start()
                except RuntimeError:  # no more threads
                    self._answered.set()
                    raise

    def _run(self) -> None:
        try:
            self._known = _resolve(self._host)
            # Without an address the service is not running, but it can start at any time.
            self._expires = time.monotonic() + 30 if self._known else 0
        finally:
            self._answered.set()

    def addresses(self, until: float) -> list[Address] | None:
        """Without an answer in time, the last known ones. The lookup goes on for the next check."""
        self._answered.wait(max(until - time.monotonic(), 0))
        return self._known


class Slots(Protocol):
    """How many look-ups there can be at a time, with those that were left behind."""

    def acquire(self, blocking: bool = True) -> bool: ...

    def release(self) -> None: ...


def look_up(host: str, deadline: float, slots: Slots | None = None) -> list[Address]:
    """Empty when the name is not known. Raises TimeoutError.

    getaddrinfo has no timeout, so it runs in a thread that can be left behind.
    """
    if slots and not slots.acquire(blocking=False):
        raise TooManyLookUps
    found: list[Address] = []
    done = threading.Event()

    def run() -> None:
        try:
            found.extend(_resolve(host))
        finally:
            if slots:
                slots.release()
            done.set()

    try:
        threading.Thread(target=run, daemon=True).start()
    except RuntimeError:  # no more threads
        if slots:
            slots.release()
        raise
    if not done.wait(max(deadline - time.monotonic(), 0)):
        raise TimeoutError
    return found


def is_this_machine(address: Address) -> bool:
    """Whether a connection to it would come from the same address. Sends nothing.

    False for loopback, which every caller decides about by itself.
    """
    if address.is_loopback:
        return False
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((str(address), 9))
            return ip_address(probe.getsockname()[0]) == address
    except OSError:
        return False


def _resolve(host: str) -> list[Address]:
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    return [_plain(str(sockaddr[0])) for *_, sockaddr in found]


def _plain(text: str) -> Address:
    address = ip_address(text)
    return getattr(address, "ipv4_mapped", None) or address
