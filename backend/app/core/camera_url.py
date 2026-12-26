"""What counts as a camera address, and how it is shown without its password."""

import re
from urllib.parse import SplitResult, urlsplit

from app.core.redact import MASK, mask_parameters


def parse_camera_url(url: str) -> SplitResult:
    """Raises ValueError with a message for users. It never repeats the address."""
    if re.search(r'[^\x21-\x7e]|["<>\\]', url):
        raise ValueError("must not contain spaces or special characters; percent-encode them")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("must have a valid host and a port from 1 to 65535") from None
    if parts.scheme not in ("rtsp", "rtsps"):
        raise ValueError("must start with rtsp:// or rtsps://")
    # A "/" or "@" in a password moves the point where the host seems to begin.
    if url.count("@") > ("@" in parts.netloc):
        raise ValueError(
            "must contain @ only between password and host; "
            "in a password or path write @ as %40 and / as %2F"
        )
    if not host:
        raise ValueError("must contain a host")
    if port == 0:
        raise ValueError("must have a port from 1 to 65535")
    return parts


def mask_url(url: str) -> str:
    """The address without its password. Hidden completely when it is not a valid address."""
    try:
        parts = parse_camera_url(url)
    except ValueError:
        return MASK
    user, colon, _ = parts.netloc.rpartition("@")[0].partition(":")
    host = parts.netloc.rpartition("@")[2]
    login = f"{user}:{MASK}@" if colon else f"{user}@" if user else ""
    rest = url.split("://", 1)[1][len(parts.netloc) :]
    return f"{parts.scheme}://{login}{host}{mask_parameters(rest)}"


def keep_stored_password(url: str, stored: str) -> str:
    """Undo the masking of an address that a client read from the API and sends back.

    The stored password is only reused for the same user, host and port. Otherwise anyone able
    to edit a camera could have its password sent to an address of their choice.
    """
    if MASK not in url:
        return url
    if url == mask_url(stored):
        return stored
    try:
        old = parse_camera_url(stored)
    except ValueError:
        old = None
    new = urlsplit(url)
    if (
        old
        and old.password
        and new.password == MASK
        and (new.scheme, new.username, new.hostname, new.port)
        == (old.scheme, old.username, old.hostname, old.port)
    ):
        url = url.replace(f":{MASK}@", f":{old.password}@", 1)
    if MASK in url:
        raise ValueError("The password is masked. Send the full URL with the real password.")
    return url
