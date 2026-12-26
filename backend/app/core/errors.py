"""Errors the API reports to its users. The codes are part of the API."""

from typing import Any


class NightglassError(Exception):
    status = 500

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class NotFound(NightglassError):
    status = 404


class Conflict(NightglassError):
    status = 409


class Invalid(NightglassError):
    status = 422


class TooLarge(NightglassError):
    status = 413


class BadGateway(NightglassError):
    status = 502


class Unavailable(NightglassError):
    status = 503
