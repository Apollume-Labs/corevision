"""Keep camera passwords out of logs and messages. For a camera address, see camera_url.py."""

import re

MASK = "***"

# Greedy on purpose: passwords can contain spaces, slashes, ";" and "@". Hiding too much of a log
# line is fine, hiding too little is not.
_USERINFO = re.compile(r"(\w[\w+.-]*://)([^\n]*)@")
_USER_AND_PASSWORD = re.compile(r"([^:]*?)(?::|%3a)", re.IGNORECASE)
# Many cameras take the password in the path or query: /user=admin_password=secret
_PARAMETER = re.compile(
    r"([\w.%-]*(?:pass|pwd|psw|pw|secret|token|auth|key|cred)[\w.%-]*=)[^&\n]*", re.IGNORECASE
)


def mask_parameters(text: str) -> str:
    return _PARAMETER.sub(rf"\1{MASK}", text)


def mask_userinfo(userinfo: str) -> str:
    """user:password becomes user:***. An encoded colon counts too."""
    match = _USER_AND_PASSWORD.match(userinfo)
    if not match:
        return userinfo
    # With one of these the user name may well be a part of the password.
    user = MASK if re.search(r"[@/\s]", match[1]) else match[1]
    return f"{user}:{MASK}"


def mask_credentials(text: str) -> str:
    """Remove the passwords of all addresses in a text."""
    lines = []
    for line in text.split("\n"):
        masked = _USERINFO.sub(lambda found: f"{found[1]}{mask_userinfo(found[2])}@", line)
        before, scheme_end, rest = masked.partition("://")
        lines.append(before + scheme_end + mask_parameters(rest))
    return "\n".join(lines)
