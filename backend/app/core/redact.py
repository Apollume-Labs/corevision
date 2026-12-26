"""Keep camera passwords out of logs and messages. For a camera address, see camera_url.py."""

import re

MASK = "***"

# Greedy on purpose: passwords can contain spaces, slashes and "@". Hiding too much of a log line
# is fine, hiding too little is not.
_USERINFO = re.compile(r"(\w[\w+.-]*://[^:/@\s]*):[^\n]*@")
# Many cameras take the password in the path or query: /user=admin_password=secret
_PARAMETER = re.compile(
    r"([\w.%-]*(?:pass|pwd|pw|secret|token|auth|key|cred)[\w.%-]*=)[^&;\n]*", re.IGNORECASE
)


def mask_parameters(text: str) -> str:
    return _PARAMETER.sub(rf"\1{MASK}", text)


def mask_credentials(text: str) -> str:
    """Remove the passwords of all addresses in a text."""
    lines = []
    for line in text.split("\n"):
        before, scheme_end, rest = _USERINFO.sub(rf"\1:{MASK}@", line).partition("://")
        lines.append(before + scheme_end + mask_parameters(rest))
    return "\n".join(lines)
