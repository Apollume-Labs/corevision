"""Keep camera passwords out of logs and messages."""

import re

MASK = "***"

# Greedy on purpose: passwords can contain spaces, slashes and "@". Hiding too much is fine, hiding
# too little is not. Unlike the backend, which shows addresses to users, this hides the user too.
_USERINFO = re.compile(r"(\w[\w+.-]*://)[^\n]*@")
# Many cameras take the password in the path or query: /user=admin_password=secret
_PARAMETER = re.compile(
    r"([\w.%-]*(?:pass|pwd|psw|pw|secret|token|auth|key|cred)[\w.%-]*=)[^&\n]*", re.IGNORECASE
)


def mask_credentials(text: str) -> str:
    """Remove the credentials of all addresses in a text."""
    lines = []
    for line in text.split("\n"):
        before, scheme_end, rest = _USERINFO.sub(rf"\1{MASK}@", line).partition("://")
        lines.append(before + scheme_end + _PARAMETER.sub(rf"\1{MASK}", rest))
    return "\n".join(lines)
