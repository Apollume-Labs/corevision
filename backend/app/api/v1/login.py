from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.deps import LoginDep
from app.api.login import (
    PLAIN_COOKIE,
    SECURE_COOKIE,
    IdentityDep,
    credential_of,
    needs_secure_cookie,
)
from app.core.passwords import LEAST, MOST
from app.schemas.common import Name, PathId
from app.schemas.common import Request as Body
from app.services.login import SESSION_MOST, Scope

router = APIRouter(prefix="/api/v1", tags=["login"])

NewPassword = Annotated[SecretStr, Field(min_length=LEAST, max_length=MOST)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=MOST)]


class SessionResponse(BaseModel):
    state: Literal["setup_required", "login_required", "logged_in"]
    name: str | None = Field(default=None, description="Of the account, only when logged in")


class Setup(Body):
    code: str = Field(max_length=100, description="From the log of the backend")
    name: Name
    password: NewPassword


class LogIn(Body):
    name: str = Field(max_length=100)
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
    secret = login.set_up(data.code, data.name, data.password.get_secret_value())
    _set_cookie(response, secret, secure=secure)


@router.post("/session", status_code=204)
def log_in(data: LogIn, request: Request, response: Response, login: LoginDep) -> None:
    """429 after several wrong attempts, with the seconds to wait in Retry-After."""
    secure = needs_secure_cookie(request)
    _set_cookie(response, login.log_in(data.name, data.password.get_secret_value()), secure=secure)


@router.delete("/session", status_code=204)
def log_out(
    response: Response, login: LoginDep, identity: IdentityDep, everywhere: bool = False
) -> None:
    login.log_out(identity, everywhere=everywhere)
    response.delete_cookie(SECURE_COOKIE, secure=True, httponly=True, samesite="strict")
    response.delete_cookie(PLAIN_COOKIE, httponly=True, samesite="strict")


@router.put("/account/password", status_code=204)
def change_password(
    data: PasswordChange, request: Request, response: Response, login: LoginDep, _: IdentityDep
) -> None:
    """Ends all other sessions. API tokens stay."""
    secure = needs_secure_cookie(request)
    secret = login.change_password(
        data.old_password.get_secret_value(), data.new_password.get_secret_value()
    )
    _set_cookie(response, secret, secure=secure)


@router.get("/tokens", response_model=list[TokenResponse])
def list_tokens(login: LoginDep) -> object:
    return login.tokens()


@router.post("/tokens", status_code=201)
def add_token(data: TokenCreate, login: LoginDep) -> NewToken:
    token, secret = login.add_token(data.name, data.scope, data.days)
    return NewToken(**TokenResponse.model_validate(token).model_dump(), token=secret)


@router.delete("/tokens/{token_id}", status_code=204)
def remove_token(token_id: PathId, login: LoginDep) -> None:
    login.remove_token(token_id)


def _set_cookie(response: Response, secret: str, *, secure: bool) -> None:
    # One of the other kind, from an earlier address of the dashboard, must not get in the way.
    other = PLAIN_COOKIE if secure else SECURE_COOKIE
    response.delete_cookie(other, secure=not secure, httponly=True, samesite="strict")
    response.set_cookie(
        SECURE_COOKIE if secure else PLAIN_COOKIE,
        secret,
        max_age=int(SESSION_MOST.total_seconds()),
        path="/",
        secure=secure,
        httponly=True,
        samesite="strict",
    )
