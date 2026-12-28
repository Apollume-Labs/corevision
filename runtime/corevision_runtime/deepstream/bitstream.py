"""Parameter sets of H.264 and H.265, which a decoder needs before the first picture."""

import base64
import re
from collections.abc import Callable

START = b"\x00\x00\x00\x01"
_UNIT = re.compile(rb"\x00\x00\x01(.)", re.DOTALL)


def parameter_sets(codec: str, field: Callable[[str], str | None]) -> bytes:
    """The ones that a camera announces in its SDP. `field` reads a field of the RTP caps."""
    names = {"h264": ["sprop-parameter-sets"], "h265": ["sprop-vps", "sprop-sps", "sprop-pps"]}
    found = b""
    for name in names[codec]:
        for part in (field(name) or "").split(","):
            try:
                unit = base64.b64decode(part, validate=True)
            except ValueError:  # also for letters that are not ASCII
                continue
            found += START + unit if unit else b""
    return found


def has_parameter_sets(codec: str, frame: bytes) -> bool:
    """Whether a key frame in byte-stream format brings its own."""
    for match in _UNIT.finditer(frame[:2000]):
        kind = match[1][0] & 0x1F if codec == "h264" else (match[1][0] >> 1) & 0x3F
        if kind == (7 if codec == "h264" else 33):
            return True
    return False
