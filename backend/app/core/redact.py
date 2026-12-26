"""Keep camera passwords out of logs and messages. For a camera address, see camera_url.py."""

import re

MASK = "***"

# Greedy on purpose: passwords can contain spaces, slashes, ";" and "@". Hiding too much of a log
# line is fine, hiding too little is not.
_USERINFO = re.compile(r"(\w[\w+.-]*://)([^\n]*)@")
_USER_AND_PASSWORD = re.compile(r"([^:]*?)(?::|%3a)", re.IGNORECASE)
# Many cameras take the password in the path or query: /user=admin_password=secret
_NAME = r"[\w.%-]*(?:pass|pwd|psw|pw|secret|token|auth|key|cred)[\w.%-]*|(?<![\w.%-])p"
_PARAMETER = re.compile(
    # A colon only counts where a parameter can begin, because it also follows a host name.
    rf"((?:{_NAME})(?:=|%3d)|(?<=[?&;/])(?:{_NAME})(?::|%3a))"
    # Parts after "&" without a "=" belong to a password that holds a "&".
    r"[^&\n]*(?:&[^&=\n]*(?=[&\n]|\Z))*",
    re.IGNORECASE,
)


def mask_parameters(text: str) -> str:
    return _PARAMETER.sub(rf"\1{MASK}", text)


def mask_userinfo(userinfo: str) -> str:
    """user:password becomes user:***. An encoded colon counts too."""
    match = _USER_AND_PASSWORD.match(userinfo)
    user = match[1] if match else userinfo
    # Anything unusual may well be a password that was not separated by a colon.
    shown = user if re.fullmatch(r"[\w.-]*", user) else MASK
    return f"{shown}:{MASK}" if match else shown


def mask_credentials(text: str) -> str:
    """Remove the passwords of all addresses in a text."""
    lines = []
    for line in text.split("\n"):
        masked = _USERINFO.sub(lambda found: f"{found[1]}{mask_userinfo(found[2])}@", line)
        before, scheme_end, rest = masked.partition("://")
        lines.append(before + scheme_end + mask_parameters(rest))
    return "\n".join(lines)
