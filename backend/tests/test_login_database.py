"""The account, sessions and tokens, with a real database."""

import logging
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.config import Settings
from app.core.errors import CoreVisionError, TooMany
from app.main import create_app
from app.services.login import MOST_TOKENS, Credential, Identity, Login
from tests.helpers import API, BASE_URL, error_code

PASSWORD = "four plain small words"
OTHER = "another row of small words"
OWN_PAGE = {"Origin": BASE_URL}


class Clock:
    def __init__(self) -> None:
        self.time = datetime(2026, 12, 27, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.time

    def go(self, **span: float) -> None:
        self.time += timedelta(**span)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def login(engine: Engine, clock: Clock) -> Login:
    with engine.begin() as connection:
        for table in ("sessions", "accounts", "api_tokens", "setup_code"):
            connection.execute(text(f"DELETE FROM {table}"))
    return Login(engine, clock)


@pytest.fixture
def session(login: Login) -> str:
    code = login.new_setup_code()
    assert code is not None
    return login.set_up(code, "Admin", PASSWORD).session


def person(login: Login, session: str) -> Identity:
    found = login.check(Credential.of("session", session))
    assert found
    return found


def works(login: Login, secret: str, kind: str = "session") -> bool:
    assert kind in ("session", "token")
    return login.check(Credential.of(kind, secret)) is not None  # type: ignore[arg-type]


def code_of(error: pytest.ExceptionInfo[CoreVisionError]) -> str:
    return error.value.code


# ---- The first start


def test_the_setup_code_is_needed_and_works_once(login: Login) -> None:
    assert not login.is_set_up()
    old, code = login.new_setup_code(), login.new_setup_code()
    assert old and code
    assert len(code.replace("-", "")) == 32
    for wrong in (old, "", "0000"):
        with pytest.raises(CoreVisionError) as error:
            login.set_up(wrong, "Admin", PASSWORD)
        assert code_of(error) == "wrong_setup_code"
    with pytest.raises(CoreVisionError) as error:
        login.set_up(code, "Admin", "aaaaaaaaaaaaaaaa")
    assert code_of(error) == "weak_password"
    secret = login.set_up(f" {code.upper()} ", "Admin", PASSWORD).session
    assert login.is_set_up()
    assert works(login, secret)
    assert login.new_setup_code() is None
    with pytest.raises(CoreVisionError) as error:
        login.set_up(code, "Second", PASSWORD)
    assert code_of(error) == "already_set_up"


def test_two_setups_at_once_make_one_account(login: Login, engine: Engine) -> None:
    code = login.new_setup_code()
    assert code

    def try_it(name: str) -> bool:
        try:
            login.set_up(code, name, PASSWORD)
        except CoreVisionError:
            return False
        return True

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_it, ("One", "Two"))) == [False, True]
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM accounts")) == 1


def test_no_secret_is_stored(login: Login, session: str, engine: Engine) -> None:
    token = login.add_token("Prometheus", "read", None)[1]
    with engine.connect() as connection:
        rows = [
            str(row)
            for table in ("accounts", "sessions", "api_tokens")
            for row in connection.execute(text(f"SELECT * FROM {table}"))
        ]
    assert len(rows) == 3
    for secret in (PASSWORD, session, token, token.removeprefix("ng_")):
        assert secret not in "".join(rows)


# ---- Log in


def test_log_in(login: Login, session: str) -> None:
    second = login.log_in(" admin ", PASSWORD).session
    assert second != session
    assert works(login, second)
    messages = set()
    for name, password in (("Admin", "wrong"), ("Nobody", PASSWORD), ("", "")):
        with pytest.raises(CoreVisionError) as error:
            login.log_in(name, password)
        messages.add((error.value.code, error.value.message))
    assert len(messages) == 1


def test_guessing_has_to_wait_longer_each_time(
    login: Login, session: str, clock: Clock, engine: Engine
) -> None:
    def guess() -> int:
        """The seconds to wait. 0: the password was looked at."""
        with pytest.raises(CoreVisionError) as error:
            login.log_in("Admin", "wrong")
        return error.value.details.get("retry_after", 0)

    assert [guess() for _ in range(5)] == [0] * 5
    waits = []
    for _ in range(9):
        wait = guess()
        assert wait > 0
        waits.append(wait)
        with pytest.raises(TooMany):  # also the right one
            Login(engine, clock).log_in("Admin", PASSWORD)  # nor does a restart help
        clock.go(seconds=wait)
        assert guess() == 0
    assert waits == sorted(waits)
    assert waits[0] <= 2
    assert waits[-1] in (60, 61)
    assert works(login, session)  # who is logged in stays so
    clock.go(seconds=61)
    login.log_in("Admin", PASSWORD)
    assert [guess() for _ in range(5)] == [0] * 5
    assert guess() > 0
    clock.go(hours=1)
    assert guess() == 0


def test_many_guesses_at_once_do_not_slip_through(login: Login, session: str) -> None:
    def guess(_: int) -> bool:
        try:
            login.log_in("Admin", "wrong")
        except TooMany:
            return False
        except CoreVisionError:
            return True
        raise AssertionError

    with ThreadPoolExecutor(12) as pool:
        assert sum(pool.map(guess, range(12))) <= 5


def fail(login: Login, times: int, browser: str = "") -> None:
    for _ in range(times):
        with pytest.raises(CoreVisionError) as error:
            login.log_in("Admin", "wrong", browser)
        assert code_of(error) == "wrong_login"


def test_strangers_who_guess_do_not_lock_out_a_known_browser(login: Login, clock: Clock) -> None:
    code = login.new_setup_code()
    assert code
    first = login.set_up(code, "Admin", PASSWORD)
    fail(login, 5)
    for false in ("", ".", first.browser[:-1] + "x", "other." + first.browser.split(".")[1]):
        with pytest.raises(TooMany):
            login.log_in("Admin", PASSWORD, false)
    second = login.log_in("Admin", PASSWORD, first.browser)
    assert works(login, second.session)
    with pytest.raises(TooMany):  # which did not help the strangers
        login.log_in("Admin", PASSWORD)
    # It has a count of its own, and so is no way to guess faster.
    fail(login, 5, first.browser)
    with pytest.raises(TooMany):
        login.log_in("Admin", PASSWORD, first.browser)
    login.log_in("Admin", PASSWORD, second.browser)
    # It ends with the password.
    login.change_password(person(login, second.session), PASSWORD, OTHER)
    with pytest.raises(TooMany):
        login.log_in("Admin", OTHER, second.browser)


def test_a_clock_that_was_set_back_does_not_block_for_long(
    login: Login, session: str, clock: Clock
) -> None:
    fail(login, 5)
    clock.go(days=-1)
    with pytest.raises(TooMany) as error:
        login.log_in("Admin", PASSWORD)
    assert error.value.details["retry_after"] <= 2


# ---- Sessions


def test_guessing_the_old_password_ends_the_session(login: Login, session: str) -> None:
    fail(login, 5)  # strangers do not count here
    who = person(login, session)
    for _ in range(5):
        with pytest.raises(CoreVisionError) as error:
            login.change_password(who, "wrong", OTHER)
        assert code_of(error) == "wrong_login"
    with pytest.raises(CoreVisionError) as error:
        login.change_password(who, PASSWORD, OTHER)
    assert code_of(error) == "login_required"
    assert not works(login, session)


def test_a_busy_moment_is_no_wrong_attempt(
    login: Login, session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*_: str) -> bool:
        raise TooMany("busy", "Try again.", retry_after=1)

    who = person(login, session)
    with monkeypatch.context() as patch:
        patch.setattr("app.services.login.is_password", busy)
        for _ in range(8):
            with pytest.raises(TooMany):
                login.change_password(who, PASSWORD, OTHER)
    login.change_password(who, PASSWORD, OTHER)


def test_no_session_of_the_old_password_survives_a_change(
    login: Login, session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    who, looked, go_on = person(login, session), Event(), Event()

    def slow(password: str, stored: str) -> bool:
        looked.set()
        return go_on.wait(20)

    with ThreadPoolExecutor(1) as pool:
        with monkeypatch.context() as patch:
            patch.setattr("app.services.login.is_password", slow)
            late = pool.submit(login.log_in, "Admin", PASSWORD)
            assert looked.wait(20)
        login.change_password(who, PASSWORD, OTHER)
        go_on.set()
        assert isinstance(late.exception(20), CoreVisionError)


def test_a_check_that_nobody_used_does_not_prolong(
    login: Login, session: str, clock: Clock
) -> None:
    credential = Credential.of("session", session)
    for _ in range(11):
        clock.go(hours=1)
        assert login.check(credential, used=False)
    assert login.known(credential) is None  # so the next request is looked at, and counts
    clock.go(hours=1)
    assert login.check(credential, used=False) is None


def test_a_check_during_a_log_out_is_not_remembered(
    login: Login, session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    credential, who, read = (
        Credential.of("session", session),
        person(login, session),
        login._session,
    )

    def then_log_out(*arguments: Any) -> Identity | None:
        found = read(*arguments)
        login.log_out(who)
        return found

    monkeypatch.setattr(login, "_session", then_log_out)
    login.check(credential)
    assert login.known(credential) is None


def test_a_session_ends_by_itself(login: Login, session: str, clock: Clock) -> None:
    for _ in range(14):  # 6 days and 22 hours, never 12 hours without a request
        clock.go(hours=11, minutes=50)
        assert works(login, session)
    clock.go(hours=3)
    assert not works(login, session)
    second = login.log_in("Admin", PASSWORD).session
    clock.go(hours=12)
    assert not works(login, second)


def test_log_out(login: Login, session: str) -> None:
    second, third = (login.log_in("Admin", PASSWORD).session for _ in range(2))
    credential = Credential.of("session", second)
    identity = login.check(credential)
    assert identity
    assert login.known(credential) == identity
    login.log_out(identity)
    assert login.known(credential) is None
    assert [works(login, each) for each in (session, second, third)] == [True, False, True]
    identity = login.check(Credential.of("session", third))
    assert identity
    login.log_out(identity, everywhere=True)
    assert not works(login, session)
    assert not works(login, third)


def test_a_new_password_ends_all_sessions(login: Login, session: str) -> None:
    token = login.add_token("Prometheus", "read", None)[1]
    with pytest.raises(CoreVisionError) as error:
        login.change_password(person(login, session), "wrong", OTHER)
    assert code_of(error) == "wrong_login"
    with pytest.raises(CoreVisionError) as error:
        login.change_password(person(login, session), PASSWORD, "Admin Admin Admin")
    assert code_of(error) == "weak_password"
    assert works(login, session)
    new = login.change_password(person(login, session), PASSWORD, OTHER).session
    assert works(login, new)
    assert not works(login, session)
    assert works(login, token, "token")
    with pytest.raises(CoreVisionError):
        login.log_in("Admin", PASSWORD)
    login.log_in("Admin", OTHER)


# ---- Tokens


def test_tokens(login: Login, session: str, clock: Clock) -> None:
    for_ever, first = login.add_token("Prometheus", "read", None)
    _, second = login.add_token("Lights", "control", 1)
    identity = login.check(Credential.of("token", first))
    assert identity
    assert identity.scope == "read"
    assert not works(login, first, "session")
    assert not works(login, session, "token")
    assert [(t.name, t.last_used_at is None) for t in login.tokens()] == [
        ("Prometheus", False),
        ("Lights", True),
    ]
    clock.go(days=1)
    assert works(login, first, "token")
    assert not works(login, second, "token")
    login.remove_token(for_ever.id)
    assert not works(login, first, "token")
    with pytest.raises(CoreVisionError) as error:
        login.remove_token(for_ever.id)
    assert code_of(error) == "token_not_found"


def test_the_number_of_tokens_has_an_end(login: Login) -> None:
    for number in range(MOST_TOKENS):
        login.add_token(str(number), "read", None)
    with pytest.raises(CoreVisionError) as error:
        login.add_token("one more", "read", None)
    assert code_of(error) == "too_many_tokens"


# ---- From the computer itself


def test_reset(login: Login, session: str) -> None:
    token = login.add_token("Prometheus", "read", None)[1]
    code = login.reset(tokens=False)
    assert not login.is_set_up()
    assert not works(login, session)
    assert works(login, token, "token")
    login.set_up(code, "New", OTHER)
    login.reset(tokens=True)
    assert not works(login, token, "token")


def test_the_reset_program(login: Login, session: str) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "app.reset_login"], capture_output=True, text=True, check=True
    )
    code = done.stdout.strip().splitlines()[-1].strip()
    assert not works(login, session)
    assert works(login, login.set_up(code, "New", OTHER).session)


# ---- All of it, as a browser does it


@pytest.fixture
def browser(settings: Settings, login: Login) -> Iterator[TestClient]:
    app = create_app(settings, poll_seconds=3600)
    with TestClient(app, base_url=BASE_URL, headers=OWN_PAGE) as client:
        yield client


def state(browser: TestClient) -> dict[str, object]:
    found = browser.get(f"{API}/session")
    assert found.status_code == 200
    return found.json()


def test_from_setup_to_log_out(browser: TestClient, engine: Engine) -> None:
    assert state(browser)["state"] == "setup_required"
    code = Login(engine).new_setup_code()
    data = {"code": code, "name": "Admin", "password": "short"}
    refused = browser.post(f"{API}/setup", json=data)
    assert error_code(refused, 422) == "validation_error"
    assert "short" not in refused.text.replace("too short", "")
    made = browser.post(f"{API}/setup", json=data | {"password": PASSWORD})
    assert made.status_code == 204, made.text
    set_cookie = [c for c in made.headers.get_list("Set-Cookie") if c.startswith("corevision=")]
    for part in ("HttpOnly", "SameSite=strict", "Path=/", "Max-Age=604800"):
        assert part in set_cookie[0]
    assert "Domain" not in set_cookie[0]
    assert browser.cookies.get("corevision-browser")
    assert state(browser) == {"state": "logged_in", "name": "Admin"}
    assert browser.get(f"{API}/cameras").json() == []

    token = browser.post(f"{API}/tokens", json={"name": "Lights", "scope": "read"}).json()
    listed = browser.get(f"{API}/tokens").json()
    assert [each["name"] for each in listed] == ["Lights"]
    assert "token" not in listed[0]
    other = {"Authorization": f"Bearer {token['token']}"}
    assert browser.get("/metrics", headers=other).status_code == 200
    assert browser.delete(f"{API}/tokens/{token['id']}").status_code == 204
    assert browser.get("/metrics", headers=other).status_code == 401

    change = {"old_password": PASSWORD, "new_password": OTHER}
    assert browser.put(f"{API}/account/password", json=change).status_code == 204
    assert browser.get(f"{API}/cameras").status_code == 200
    assert browser.delete(f"{API}/session").status_code == 204
    assert state(browser) == {"state": "login_required", "name": None}
    assert browser.cookies.get("corevision-browser")  # stays, for the next login
    assert error_code(browser.get(f"{API}/cameras"), 401) == "login_required"

    wrong = browser.post(f"{API}/session", json={"name": "Admin", "password": PASSWORD})
    assert error_code(wrong, 401) == "wrong_login"
    right = {"name": "Admin", "password": OTHER}
    assert browser.post(f"{API}/session", json=right).status_code == 204
    assert browser.get(f"{API}/cameras").status_code == 200


def test_the_answer_says_how_long_to_wait(session: str, browser: TestClient) -> None:
    for _ in range(5):
        browser.post(f"{API}/session", json={"name": "a", "password": "b"})
    answer = browser.post(f"{API}/session", json={"name": "a", "password": "b"})
    # The clock of the fixture is not the one of the app, so the wait begins with these attempts.
    assert error_code(answer, 429) == "too_many_attempts"
    assert int(answer.headers["Retry-After"]) >= 1


def test_the_log_says_what_happened_but_no_secret(
    login: Login, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    code = login.new_setup_code()
    assert code
    entry = login.set_up(code, "Admin", PASSWORD)
    with pytest.raises(CoreVisionError):
        login.log_in("Admin", "wrong guess")
    token, sent = login.add_token("Lights", "control", None)
    login.remove_token(token.id)
    login.change_password(person(login, entry.session), PASSWORD, OTHER)
    for text_ in ("account was made", "login failed", "token 1", "password was changed"):
        assert text_.replace("token 1", f"token {token.id}") in caplog.text
    for hidden in (code, entry.session, entry.browser, sent, PASSWORD, OTHER, "wrong guess"):
        assert hidden not in caplog.text
