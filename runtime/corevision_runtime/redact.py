"""Keep camera passwords out of logs and messages."""

import re

MASK = "***"

# Hiding too much is fine, hiding too little is not. The text comes from outside and can be long, so
# everything here takes time in proportion to its length: no pattern may try the same letters twice.
_SCHEME_END = re.compile(r"\w[+.-]*+://")
_WORD = re.compile(r"[\w.%-]++")
_ENCODED = re.compile("%3d", re.IGNORECASE)
_SECRET = re.compile(r"pass|pwd|psw|pw|secret|token|auth|key|cred", re.IGNORECASE)
_AUTHORIZATION = re.compile(r"(authorization[\"']?+\s*+[:=]\s*+)[^\n]*", re.IGNORECASE)


def _mask_address(line: str) -> str:
    """From the first "://" to the last "@": passwords can contain spaces, slashes and "@".

    Unlike the backend, which shows addresses to users, this hides the user too.
    """
    scheme, end = _SCHEME_END.search(line), line.rfind("@")
    return line[: scheme.end()] + MASK + line[end:] if scheme and scheme.end() <= end else line


def _mask_parameter(part: str) -> str:
    """Many cameras take the password in the path or query: /user=admin_password=secret"""
    for word in _WORD.finditer(part):
        # The "=" can be encoded, and is then in the middle of the word.
        encoded = _ENCODED.search(part, word.start(), word.end())
        name_end = encoded.start() if encoded else word.end()
        if part[word.start() : name_end].lower() != "p":
            secret = _SECRET.search(part, word.start(), word.end())
            if not secret:
                continue
            encoded = _ENCODED.search(part, secret.end(), word.end())
        if encoded:
            return part[: encoded.end()] + MASK
        if part.startswith("=", word.end()):
            return part[: word.end() + 1] + MASK
    return part


def mask_credentials(text: str) -> str:
    """Remove the credentials of all addresses in a text, and what is named like a secret."""
    lines = []
    for line in text.split("\n"):
        line = _AUTHORIZATION.sub(rf"\1{MASK}", _mask_address(line))
        lines.append("&".join(_mask_parameter(part) for part in line.split("&")))
    return "\n".join(lines)
