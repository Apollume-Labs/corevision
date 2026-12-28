"""Who may use CoreVision: one administrator, their sessions, and tokens for other programs.

The rules are in docs/adr/0006-login.md.
"""

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hmac import compare_digest
from typing import Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, Invalid, NotFound, TooMany, Unauthorized
from app.core.passwords import hash_password, is_old, is_password, weakness
from app.infrastructure.database import lock_configuration
from app.models.login import Account, ApiToken, LoginSession, SetupCode

SESSION_MOST = timedelta(days=7)
SESSION_IDLE = timedelta(hours=12)
FREE_FAILURES = 5  # after these, each further attempt has to wait
LONGEST_WAIT = 60.0
FORGET_FAILURES = timedelta(hours=1)
REMEMBER_SECONDS = 5.0  # a check, so long can something that ended elsewhere still work here
MOST_TOKENS = 50
TOKEN_PREFIX = "cv_"  # noqa: S105 - so that a token in a file or log can be recognised

Scope = Literal["read", "control"]
_WRONG = ("wrong_login", "The name or the password is not right.")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Credential:
    """What a request brings, without the secret itself."""

    kind: Literal["session", "token"]
    hashed: str

    @classmethod
    def of(cls, kind: Literal["session", "token"], secret: str) -> "Credential":
        return cls(kind, _hash(secret))


@dataclass(frozen=True)
class Identity:
    credential: Credential
    id: int  # of the session or token
    scope: Literal["all", "read", "control"]


@dataclass(frozen=True)
class Entry:
    """What a browser gets when it logs in."""

    session: str
    # It proves an earlier login, and opens nothing. Whoever has it does not wait behind strangers
    # who guess. It ends with the password.
    browser: str


class Login:
    """Safe to call from many threads."""

    def __init__(self, engine: Engine, now: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._now = now or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()  # for everything below
        self._checked: dict[Credential, tuple[float, Identity]] = {}
        self._forgotten = 0
        self._browsers: dict[str, tuple[int, datetime | None]] = {}  # wrong attempts of known ones
        self._changes: dict[int, int] = {}  # wrong old passwords, by session

    # ---- Each request

    def known(self, credential: Credential) -> Identity | None:
        """Checked a moment ago. Does not ask the database."""
        at, identity = self._checked.get(credential, (0.0, None))
        return identity if identity and time.monotonic() - at < REMEMBER_SECONDS else None

    def check(self, credential: Credential, *, used: bool = True) -> Identity | None:
        """`used`: somebody is there, so the session goes on."""
        before = self._forgotten
        with Session(self._engine) as db:
            find = self._session if credential.kind == "session" else self._token
            identity = find(db, credential, used)
            db.commit()
        with self._lock:
            if identity is None:
                self._checked.pop(credential, None)
            # Not when it can have ended since it was read. Nor when nobody used it: then the next
            # request would not be noted as use.
            elif used and before == self._forgotten:
                if len(self._checked) > 1000:
                    self._checked.clear()
                self._checked[credential] = time.monotonic(), identity
        return identity

    def _forget(self) -> None:
        with self._lock:
            self._forgotten += 1
            self._checked.clear()

    def _session(self, db: Session, credential: Credential, used: bool) -> Identity | None:
        found = db.scalar(select(LoginSession).where(LoginSession.token_hash == credential.hashed))
        if found is None:
            return None
        now = self._now()
        if now - found.created_at >= SESSION_MOST or now - found.last_used_at >= SESSION_IDLE:
            db.execute(delete(LoginSession).where(LoginSession.id == found.id))
            return None
        if used and now - found.last_used_at >= timedelta(minutes=1):
            _touch(db, LoginSession, found.id, now)
        return Identity(credential, found.id, "all")

    def _token(self, db: Session, credential: Credential, used: bool) -> Identity | None:
        found = db.scalar(select(ApiToken).where(ApiToken.token_hash == credential.hashed))
        now = self._now()
        if found is None or (found.expires_at is not None and found.expires_at <= now):
            return None
        last = found.last_used_at
        if used and (last is None or now - last >= timedelta(hours=1)):
            _touch(db, ApiToken, found.id, now)
        return Identity(credential, found.id, "read" if found.scope == "read" else "control")

    # ---- The first start

    def is_set_up(self) -> bool:
        with Session(self._engine) as db:
            return _has_account(db)

    def new_setup_code(self) -> str | None:
        """Replaces the one before. None: there is an account, so none is needed."""
        code = "-".join(re.findall("....", secrets.token_hex(16)))
        with Session(self._engine) as db:
            lock_configuration(db)
            if _has_account(db):
                return None
            db.execute(delete(SetupCode))
            db.add(SetupCode(id=1, code_hash=_hash(_plain(code))))
            db.commit()
        return code

    def set_up(self, code: str, name: str, password: str) -> Entry:
        """Makes the account, and logs in."""
        with Session(self._engine) as db:
            self._check_setup_code(db, code)
        _check_strength(password, name)
        hashed, now = hash_password(password), self._now()
        with Session(self._engine) as db:
            lock_configuration(db)
            self._check_setup_code(db, code)
            account = Account(name=name, password_hash=hashed, created_at=now, changed_at=now)
            db.add(account)
            db.flush()
            db.execute(delete(SetupCode))
            entry = Entry(self._add_session(db, account.id), _new_browser(hashed))
            db.commit()
        logger.info("The account was made")
        return entry

    def _check_setup_code(self, db: Session, code: str) -> None:
        if _has_account(db):
            raise Conflict("already_set_up", "There is an account already. Log in with it.")
        stored = db.scalar(select(SetupCode.code_hash))
        if stored is None or not compare_digest(stored, _hash(_plain(code))):
            logger.warning("A wrong setup code was sent")
            raise Forbidden(
                "wrong_setup_code",
                "This is not the newest setup code. "
                "Use the last one in the log, or the one that reset_login showed.",
            )

    # ---- The administrator

    def log_in(self, name: str, password: str, browser: str = "") -> Entry:
        """`browser`: what it got at an earlier login, if there was one."""
        now = self._now()
        with Session(self._engine) as db:
            # Counted before the password is looked at, so that many at once cannot slip through.
            account = db.scalar(select(Account).order_by(Account.id).limit(1).with_for_update())
            if account is None:
                raise Unauthorized("setup_required", "There is no account yet.")
            known = _is_known(browser, account.password_hash)
            if known:
                with self._lock:
                    self._browsers[browser] = _next(*self._browsers.get(browser, (0, None)), now)
            else:
                account.failures, account.last_failure_at = _next(
                    account.failures, account.last_failure_at, now
                )
            account_id, stored = account.id, account.password_hash
            right_name = compare_digest(_same(name).encode(), _same(account.name).encode())
            db.commit()
        if not (is_password(password, stored) and right_name):
            logger.warning("A login failed")
            raise Unauthorized(*_WRONG)
        hashed = hash_password(password) if is_old(stored) else stored
        values: dict[str, object] = {"password_hash": hashed}
        if known:
            with self._lock:
                self._browsers.pop(browser, None)
        else:
            values |= {"failures": 0, "last_failure_at": None}
        with Session(self._engine) as db:
            entry = self._enter(db, account_id, stored, values)
            db.commit()
        logger.info("Logged in")
        return entry

    def _enter(self, db: Session, account_id: int, stored: str, values: dict[str, object]) -> Entry:
        """Not when the password was changed, or the account removed, since `stored` was read."""
        same = (Account.id == account_id) & (Account.password_hash == stored)
        changed = update(Account).where(same).values(values).returning(Account.password_hash)
        hashed = db.scalar(changed)
        if hashed is None:
            raise Unauthorized(*_WRONG)
        return Entry(self._add_session(db, account_id), _new_browser(hashed))

    def _add_session(self, db: Session, account_id: int) -> str:
        now = self._now()
        db.execute(delete(LoginSession).where(LoginSession.created_at <= now - SESSION_MOST))
        secret = secrets.token_urlsafe(32)
        db.add(
            LoginSession(
                account_id=account_id, token_hash=_hash(secret), created_at=now, last_used_at=now
            )
        )
        return secret

    def change_password(self, identity: Identity, old: str, new: str) -> Entry:
        """Ends all sessions and starts a new one."""
        # A count of its own: strangers who guess at the login page must not get in the way here.
        with self._lock:
            tried = self._changes.get(identity.id, 0) + 1
            self._changes[identity.id] = tried
        if tried > FREE_FAILURES:
            self.log_out(identity)
            raise Unauthorized("login_required", "Too many wrong attempts. Log in again.")
        with Session(self._engine) as db:
            account = db.scalar(select(Account).order_by(Account.id).limit(1))
            if account is None:
                raise Unauthorized("setup_required", "There is no account yet.")
            account_id, name, stored = account.id, account.name, account.password_hash
        try:
            right = is_password(old, stored)
        except TooMany:  # too busy to look, so this was no attempt
            with self._lock:
                self._changes[identity.id] = max(self._changes.get(identity.id, 0) - 1, 0)
            raise
        if not right:
            logger.warning("A change of the password failed")
            raise Unauthorized(*_WRONG)
        with self._lock:
            self._changes.pop(identity.id, None)
        _check_strength(new, name)
        values = {"password_hash": hash_password(new), "changed_at": self._now()}
        with Session(self._engine) as db:
            # The lock first: a login at the same moment is either seen here, or refused there.
            db.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
            db.execute(delete(LoginSession))
            entry = self._enter(db, account_id, stored, values)
            db.commit()
        self._forget()
        logger.info("The password was changed, and all sessions ended")
        return entry

    def log_out(self, identity: Identity, *, everywhere: bool = False) -> None:
        which = delete(LoginSession)
        if not everywhere:
            which = which.where(LoginSession.id == identity.id)
        with Session(self._engine) as db:
            db.execute(which)
            db.commit()
        self._forget()
        logger.info("Logged out everywhere" if everywhere else "Logged out")

    def name(self) -> str:
        with Session(self._engine) as db:
            return db.scalar(select(Account.name).order_by(Account.id).limit(1)) or ""

    # ---- Tokens

    def tokens(self) -> list[ApiToken]:
        with Session(self._engine) as db:
            return [*db.scalars(select(ApiToken).order_by(ApiToken.id))]

    def add_token(self, name: str, scope: Scope, days: int | None) -> tuple[ApiToken, str]:
        """The second is the token itself. It can never be read again."""
        secret = TOKEN_PREFIX + secrets.token_urlsafe(32)
        now = self._now()
        token = ApiToken(
            name=name,
            scope=scope,
            token_hash=_hash(secret),
            created_at=now,
            expires_at=now + timedelta(days=days) if days else None,
        )
        with Session(self._engine, expire_on_commit=False) as db:
            lock_configuration(db)
            if (db.scalar(select(func.count()).select_from(ApiToken)) or 0) >= MOST_TOKENS:
                raise Conflict("too_many_tokens", f"There can be {MOST_TOKENS} tokens.")
            db.add(token)
            db.commit()
        logger.info("API token %d was made, for: %s", token.id, scope)
        return token, secret

    def remove_token(self, token_id: int) -> None:
        with Session(self._engine) as db:
            found = db.get(ApiToken, token_id)
            if found is None:
                raise NotFound("token_not_found", f"API token {token_id} does not exist.")
            db.delete(found)
            db.commit()
        self._forget()
        logger.info("API token %d was removed", token_id)

    # ---- From the computer itself

    def reset(self, *, tokens: bool) -> str:
        """Removes the account. Returns a new setup code."""
        with Session(self._engine) as db:
            # In the same order as everywhere: first the account, then its sessions.
            db.scalars(select(Account.id).with_for_update()).all()
            db.execute(delete(LoginSession))
            db.execute(delete(Account))
            if tokens:
                db.execute(delete(ApiToken))
            db.commit()
        code = self.new_setup_code()
        if code is None:
            raise Conflict("already_set_up", "Somebody made a new account just now. Try again.")
        return code


def _next(failures: int, last: datetime | None, now: datetime) -> tuple[int, datetime]:
    """Counts one more attempt, or says how long to wait before it."""
    if last is None or now - last >= FORGET_FAILURES:
        return 1, now
    if failures >= FREE_FAILURES:
        wait = min(2.0 ** min(failures - FREE_FAILURES, 10), LONGEST_WAIT)
        # Never more than that, also when the clock was set back.
        left = min(wait - (now - last).total_seconds(), wait)
        if left > 0:
            seconds = int(left) + 1
            raise TooMany(
                "too_many_attempts",
                f"Too many wrong attempts. Try again in {seconds} s.",
                retry_after=seconds,
            )
    return failures + 1, now


def _new_browser(password_hash: str) -> str:
    name = secrets.token_urlsafe(16)
    return f"{name}.{_seal(name, password_hash)}"


def _is_known(browser: str, password_hash: str) -> bool:
    name, _, seal = browser.partition(".")
    return compare_digest(seal.encode(), _seal(name, password_hash).encode())


def _seal(name: str, password_hash: str) -> str:
    return hmac.new(password_hash.encode(), name.encode(), hashlib.sha256).hexdigest()


def _touch(db: Session, table: type[LoginSession | ApiToken], row: int, now: datetime) -> None:
    db.execute(update(table).where(table.id == row).values(last_used_at=now))


def _has_account(db: Session) -> bool:
    return db.scalar(select(Account.id).limit(1)) is not None


def _check_strength(password: str, name: str) -> None:
    if problem := weakness(password, name):
        raise Invalid("weak_password", f"This password is easy to guess. {problem}")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _plain(code: str) -> str:
    return re.sub(r"[^0-9a-f]", "", code.lower())


def _same(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).casefold()
