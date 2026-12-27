"""Errors the API reports to its users. The codes are part of the API."""

from typing import Any


class NightglassError(Exception):
    status = 500
    headers: dict[str, str] | None = None

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class Unauthorized(NightglassError):
    status = 401
    headers = {"WWW-Authenticate": "Bearer"}  # noqa: RUF012 - never changed


class Forbidden(NightglassError):
    status = 403


class NotFound(NightglassError):
    status = 404


class Conflict(NightglassError):
    status = 409


class Invalid(NightglassError):
    status = 422


class TooLarge(NightglassError):
    status = 413


class TooMany(NightglassError):
    status = 429

    def __init__(self, code: str, message: str, *, retry_after: int) -> None:
        super().__init__(code, message, retry_after=retry_after)
        self.headers = {"Retry-After": str(retry_after)}


class BadGateway(NightglassError):
    status = 502


class Unavailable(NightglassError):
    status = 503
