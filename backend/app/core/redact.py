"""Keep camera passwords out of logs and messages. For a camera address, see camera_url.py."""

import re

MASK = "***"

# Outsiders choose these texts, so every function here reads them once, from left to right.
# A pattern that goes back and tries again takes seconds on a long address, and all others wait.

# Many cameras take the password in the path or query: /user=admin_password=secret
_WORD = re.compile(r"[\w.%-]+")
_SECRET_NAME = re.compile(r"pass|pwd|psw|pw|secret|token|auth|key|cred", re.IGNORECASE)
_ENCODED_EQUALS = re.compile(r"%3d", re.IGNORECASE)
_ENCODED_EQUALS_OR_COLON = re.compile(r"%3d|%3a", re.IGNORECASE)
_SCHEME_END = re.compile(r"[\w+.-]://")
_USER_AND_PASSWORD = re.compile(r"([^:]*?)(?::|%3a)", re.IGNORECASE)
_VALUE = re.compile(r"[^&\n]*")
_NEXT_PART = re.compile(r"&[^&=\n]*")


def mask_parameters(text: str) -> str:
    done = []
    start = 0
    while word := _WORD.search(text, start):
        value = _value_start(text, word)
        if value is None:
            done.append(text[start : word.end()])
            start = word.end()
        else:
            done.append(text[start:value] + MASK)
            start = _value_end(text, value)
    return "".join(done) + text[start:]


def _value_start(text: str, word: re.Match[str]) -> int | None:
    """Where the value begins, if the word is or holds the name of a secret parameter."""
    # A colon only counts where a parameter can begin, because it also follows a host name.
    colon_counts = text[word.start() - 1 : word.start()] in ("?", "&", ";", "/")
    encoded = _ENCODED_EQUALS_OR_COLON if colon_counts else _ENCODED_EQUALS
    # "p" is only a name when it stands alone. Look at it first: its value may hold another name.
    if word[0] in ("p", "P") or (word[0][0] in "pP" and encoded.match(text, word.start() + 1)):
        name_end = word.start() + 1
    elif name := _SECRET_NAME.search(word[0]):
        name_end = word.start() + name.end()
    else:
        return None
    if separator := encoded.search(text, name_end, word.end()):
        return separator.end()
    follows = text[word.end() : word.end() + 1]
    return word.end() + 1 if follows == "=" or (follows == ":" and colon_counts) else None


def _value_end(text: str, start: int) -> int:
    """Up to the next parameter. Parts after "&" without a "=" belong to a password with a "&"."""
    value = _VALUE.match(text, start)
    end = value.end() if value else start
    while (part := _NEXT_PART.match(text, end)) and text[part.end() : part.end() + 1] != "=":
        end = part.end()
    return end


def mask_userinfo(userinfo: str) -> str:
    """user:password becomes user:***. An encoded colon counts too."""
    match = _USER_AND_PASSWORD.match(userinfo)
    user = match[1] if match else userinfo
    # Anything unusual may well be a password that was not separated by a colon.
    shown = user if re.fullmatch(r"[\w.-]*", user) else MASK
    return f"{shown}:{MASK}" if match else shown


def mask_credentials(text: str) -> str:
    """Remove the passwords of all addresses in a text."""
    return "\n".join(_mask_line(line) for line in text.split("\n"))


def _mask_line(line: str) -> str:
    # Up to the last "@": passwords can contain spaces, slashes, ";" and "@". Hiding too much of a
    # log line is fine, hiding too little is not.
    scheme, at = _SCHEME_END.search(line), line.rfind("@")
    if scheme and scheme.end() <= at:
        line = line[: scheme.end()] + mask_userinfo(line[scheme.end() : at]) + line[at:]
    before, scheme_end, rest = line.partition("://")
    return before + scheme_end + mask_parameters(rest)
