"""How passwords are stored and which ones are refused."""

import base64
import hashlib
import secrets
import threading
from hmac import compare_digest
from itertools import pairwise

from app.core.errors import TooMany

LEAST, MOST = 15, 128  # characters

# scrypt with one of the settings that OWASP recommends. One hash takes 128 MiB.
_N, _R, _P = 2**17, 8, 1
_AT_ONCE = threading.BoundedSemaphore(2)  # so that many attempts cannot fill the memory
_WAIT_SECONDS = 2.0

# Parts of long passwords that everybody tries, the longest first.
_KNOWN = (
    "nightglass",
    "qwertyuiopasdfghjklzxcvbnm",
    "qwertyuiopasdfghjkl",
    "qwertyuiopasdf",
    "azertyuiopqsdfghjklm",
    "qwertzuiopasdfghjkl",
    "1qaz2wsx3edc4rfv",
    "1q2w3e4r5t6y7u8i",
    "q1w2e3r4t5y6u7i8",
    "correcthorsebatterystaple",
    "administrator",
    "changeme",
    "iloveyou",
    "passwort",
    "password",
    "qwertyuiop",
    "asdfghjkl",
    "qwerty",
    "azerty",
    "admin",
    "letmein",
)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = _scrypt(password, salt, _N, _R, _P)
    return "$".join(("scrypt", str(_N), str(_R), str(_P), _text(salt), _text(key)))


def is_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, key = stored.split("$")
    found = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    return compare_digest(found, base64.b64decode(key))


def is_old(stored: str) -> bool:
    """Made with other settings than those of now."""
    return stored.split("$")[:4] != ["scrypt", str(_N), str(_R), str(_P)]


def weakness(password: str, name: str) -> str | None:
    """Only what is easy to guess in spite of its length. There are no rules about characters."""
    plain = "".join(password.casefold().split())
    if len(set(plain)) < 5:
        return "It has too few different characters."
    for length in range(1, len(plain) // 2 + 1):
        if (plain[:length] * (len(plain) // length + 1))[: len(plain)] == plain:
            return "It repeats the same part again and again."
    left = plain
    for known in ("".join(name.casefold().split()), *_KNOWN):
        if len(known) >= 4:
            left = left.replace(known, "")
    # Rows such as 1234, dcba and aaaa count as one character.
    jumps = sum(abs(ord(b) - ord(a)) > 1 for a, b in pairwise(left))
    if not left or jumps + 1 < 6:
        return "It is little more than a name, a known password, or a row such as 1234 or qwerty."
    return None


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if not _AT_ONCE.acquire(timeout=_WAIT_SECONDS):
        raise TooMany("busy", "Too many logins at once. Try again in a moment.", retry_after=2)
    try:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32
        )
    finally:
        _AT_ONCE.release()


def _text(raw: bytes) -> str:
    return base64.b64encode(raw).decode()
