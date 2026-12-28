"""Every error leaves the API in one shape."""

import logging
import re
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError, TimeoutError
from starlette.exceptions import HTTPException

from app.core.errors import CoreVisionError
from app.core.logging import request_id_var

logger = logging.getLogger(__name__)


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any]


class ErrorResponse(BaseModel):
    error: ErrorBody
    request_id: str | None


def error_response(
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details or {}),
        request_id=request_id_var.get(),
    )
    return JSONResponse(body.model_dump(mode="json"), status, headers)


def _field_name(part: str | int) -> str:
    """Names of unknown fields come from the request, and can be anything.

    One that looks like a name is repeated, because that is how a typing error is found.
    """
    plain = isinstance(part, int) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", part)
    return str(part) if plain else "(unknown)"


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(CoreVisionError)
    async def domain_error(_: Request, error: CoreVisionError) -> JSONResponse:
        return error_response(error.status, error.code, error.message, error.details, error.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        if any(e["type"] == "json_invalid" for e in error.errors()):
            return error_response(422, "validation_error", "The request body is not valid JSON.")
        # Never include `input`: it can hold a camera password.
        fields = [
            {
                "field": ".".join(map(_field_name, e["loc"][1:])) or str(e["loc"][0]),
                "message": e["msg"].removeprefix("Value error, "),
            }
            for e in error.errors()
        ]
        names = ", ".join(dict.fromkeys(field["field"] for field in fields))
        return error_response(
            422, "validation_error", f"The request is not valid: {names}.", {"fields": fields}
        )

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        phrase = HTTPStatus(error.status_code).phrase
        code = phrase.lower().replace(" ", "_")
        return error_response(error.status_code, code, f"{phrase}.", headers=error.headers)

    @app.exception_handler(OperationalError)
    @app.exception_handler(TimeoutError)
    async def database_error(_: Request, error: Exception) -> JSONResponse:
        logger.error("The database is not available", exc_info=error)
        return error_response(
            503, "database_unavailable", "The database is not available. Try again in a moment."
        )
