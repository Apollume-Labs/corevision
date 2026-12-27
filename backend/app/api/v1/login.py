from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from app.api.deps import LoginDep
from app.api.login import (
    BROWSER,
    PLAIN_COOKIE,
    SECURE_COOKIE,
    PersonDep,
    credential_of,
    needs_secure_cookie,
)
from app.core.passwords import LEAST, MOST
from app.schemas.common import Name, PathId
from app.schemas.common import Request as Body
from app.services.login import SESSION_MOST, Entry, Scope

router = APIRouter(prefix="/api/v1", tags=["login"])


def _is_text[T: (str, SecretStr)](value: T) -> T:
    """JSON can hold halves of characters, which nothing can store."""
    try:
        (value if isinstance(value, str) else value.get_secret_value()).encode()
    except UnicodeEncodeError:
        raise ValueError("must be text") from None
    return value


NewPassword = Annotated[
    SecretStr, Field(min_length=LEAST, max_length=MOST), AfterValidator(_is_text)
]
Password = Annotated[SecretStr, Field(min_length=1, max_length=MOST), AfterValidator(_is_text)]


class SessionResponse(BaseModel):
    state: Literal["setup_required", "login_required", "logged_in"]
    name: str | None = Field(default=None, description="Of the account, only when logged in")


class Setup(Body):
    code: str = Field(max_length=100, description="From the log of the backend")
    name: Name
    password: NewPassword


class LogIn(Body):
    name: Annotated[str, Field(max_length=100), AfterValidator(_is_text)]
    password: Password


class PasswordChange(Body):
    old_password: Password
    new_password: NewPassword


class TokenCreate(Body):
    name: Name
    scope: Scope = Field(description="read: only look. control: also change, start and stop")
    days: int | None = Field(default=None, ge=1, le=3650, description="null: it does not end")


class TokenResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    scope: Scope
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None = Field(description="Exact to the hour")


class NewToken(TokenResponse):
    token: str = Field(description="Shown only now. Send it as: Authorization: Bearer <token>")


@router.get("/session")
def session(request: Request, login: LoginDep) -> SessionResponse:
    """Answers without a login, so that the dashboard knows which page to show."""
    credential = credential_of(request)
    if credential and credential.kind == "session" and login.check(credential):
        return SessionResponse(state="logged_in", name=login.name())
    return SessionResponse(state="login_required" if login.is_set_up() else "setup_required")


@router.post("/setup", status_code=204)
def set_up(data: Setup, request: Request, response: Response, login: LoginDep) -> None:
    """Make the account, once, with the setup code from the log. Logs in."""
    secure = needs_secure_cookie(request)
    entry = login.set_up(data.code, data.name, data.password.get_secret_value())
    _let_in(response, entry, secure=secure)


@router.post("/session", status_code=204)
def log_in(data: LogIn, request: Request, response: Response, login: LoginDep) -> None:
    """429 after several wrong attempts, with the seconds to wait in Retry-After."""
    secure = needs_secure_cookie(request)
    browser = request.cookies.get((SECURE_COOKIE if secure else PLAIN_COOKIE) + BROWSER, "")
    entry = login.log_in(data.name, data.password.get_secret_value(), browser)
    _let_in(response, entry, secure=secure)


@router.delete("/session", status_code=204)
def log_out(
    response: Response, login: LoginDep, person: PersonDep, everywhere: bool = False
) -> None:
    login.log_out(person, everywhere=everywhere)
    response.delete_cookie(SECURE_COOKIE, secure=True, httponly=True, samesite="strict")
    response.delete_cookie(PLAIN_COOKIE, httponly=True, samesite="strict")


@router.put("/account/password", status_code=204)
def change_password(
    data: PasswordChange,
    request: Request,
    response: Response,
    login: LoginDep,
    person: PersonDep,
) -> None:
    """Ends all other sessions. API tokens stay."""
    secure = needs_secure_cookie(request)
    entry = login.change_password(
        person, data.old_password.get_secret_value(), data.new_password.get_secret_value()
    )
    _let_in(response, entry, secure=secure)


@router.get("/tokens", response_model=list[TokenResponse])
def list_tokens(login: LoginDep, _: PersonDep) -> object:
    return login.tokens()


@router.post("/tokens", status_code=201)
def add_token(data: TokenCreate, login: LoginDep, _: PersonDep) -> NewToken:
    token, secret = login.add_token(data.name, data.scope, data.days)
    return NewToken(**TokenResponse.model_validate(token).model_dump(), token=secret)


@router.delete("/tokens/{token_id}", status_code=204)
def remove_token(token_id: PathId, login: LoginDep, _: PersonDep) -> None:
    login.remove_token(token_id)


def _let_in(response: Response, entry: Entry, *, secure: bool) -> None:
    # One of the other kind, from an earlier address of the dashboard, must not get in the way.
    other = PLAIN_COOKIE if secure else SECURE_COOKIE
    response.delete_cookie(other, secure=not secure, httponly=True, samesite="strict")
    name = SECURE_COOKIE if secure else PLAIN_COOKIE
    for cookie, value, lasts in (
        (name, entry.session, SESSION_MOST),
        (name + BROWSER, entry.browser, timedelta(days=365)),
    ):
        response.set_cookie(
            cookie,
            value,
            max_age=int(lasts.total_seconds()),
            path="/",
            secure=secure,
            httponly=True,
            samesite="strict",
        )
