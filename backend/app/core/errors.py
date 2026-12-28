"""Errors the API reports to its users. The codes are part of the API."""

from typing import Any


class CoreVisionError(Exception):
    status = 500
    headers: dict[str, str] | None = None

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class Unauthorized(CoreVisionError):
    status = 401
    headers = {"WWW-Authenticate": "Bearer"}  # noqa: RUF012 - never changed


class Forbidden(CoreVisionError):
    status = 403


class NotFound(CoreVisionError):
    status = 404


class Conflict(CoreVisionError):
    status = 409


class Invalid(CoreVisionError):
    status = 422


class TooLarge(CoreVisionError):
    status = 413


class TooMany(CoreVisionError):
    status = 429

    def __init__(self, code: str, message: str, *, retry_after: int) -> None:
        super().__init__(code, message, retry_after=retry_after)
        self.headers = {"Retry-After": str(retry_after)}


class BadGateway(CoreVisionError):
    status = 502


class Unavailable(CoreVisionError):
    status = 503
