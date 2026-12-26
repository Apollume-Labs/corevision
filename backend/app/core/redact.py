"""Keep camera passwords out of logs, errors and API responses."""

import re
from urllib.parse import urlsplit

MASK = "***"

_URL = re.compile(r'rtsps?://[^\s"<>\\]+', re.IGNORECASE)
_USERINFO = re.compile(r"^(\w+://[^/?#:]*):[^/?#]*@")
# Many cameras take the password in the path or query: /user=admin_password=secret_channel=1
_PARAMETER = re.compile(r"((?:password|passwd|pass|pwd|token|auth|key)=)[^&/;]+", re.IGNORECASE)


def _mask_url(match: re.Match[str]) -> str:
    return _PARAMETER.sub(rf"\1{MASK}", _USERINFO.sub(rf"\1:{MASK}@", match[0]))


def mask_credentials(text: str) -> str:
    """Replace the password in every RTSP URL in the text."""
    return _URL.sub(_mask_url, text)


def keep_stored_password(url: str, stored: str) -> str:
    """Undo the masking of a URL that a client read from the API and sends back.

    The stored password is only reused for the same user, host and port. Otherwise anyone able
    to edit a camera could have its password sent to an address of their choice.
    """
    if MASK not in url:
        return url
    if url == mask_credentials(stored):
        return stored
    new, old = urlsplit(url), urlsplit(stored)
    if (
        old.password
        and new.password == MASK
        and (new.scheme, new.username, new.hostname, new.port)
        == (old.scheme, old.username, old.hostname, old.port)
    ):
        url = url.replace(f":{MASK}@", f":{old.password}@", 1)
    if MASK in url:
        raise ValueError("The password is masked. Send the full URL with the real password.")
    return url
