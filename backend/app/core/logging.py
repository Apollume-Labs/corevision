"""JSON logs, one object per line."""

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

from app.core.redact import mask_credentials

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# Attributes passed with `extra=` that belong in the output.
_EXTRA = ("pipeline_id", "run_id", "client", "method", "path", "status", "duration_ms", "extension")


# PostgreSQL adds the values of the failing row, shortened so that masking cannot recognise them.
_DATABASE_DETAIL = re.compile(
    r"\nDETAIL:.*?(?=\n\[SQL:|\n\(Background|\n\nThe above|\n\nDuring handling|\Z)", re.DOTALL
)


# API tokens, see app/services/login.py. Those from before the rename begin with "ng_".
_TOKEN = re.compile(r"(cv|ng)_[A-Za-z0-9_-]{20,}")


def _clean(text: str) -> str:
    return _TOKEN.sub(r"\1_***", mask_credentials(_DATABASE_DETAIL.sub("", text)))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if request_id := request_id_var.get():
            entry["request_id"] = request_id
        for name in _EXTRA:
            if (value := getattr(record, name, None)) is not None:
                entry[name] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps({k: _clean(v) if isinstance(v, str) else v for k, v in entry.items()})


def configure_logging(level: str, *, sql: bool = False) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Not `echo=True`: that adds a second, plain text handler.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO if sql else logging.WARNING)
    # When started by its own command, Uvicorn installs text handlers before it loads the app.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # Our own middleware logs requests, without the query string.
    logging.getLogger("httpx").setLevel(logging.WARNING)  # each call to the runtime
    logging.getLogger("uvicorn.access").disabled = True
    # Who came in, and the setup code: also when LOG_LEVEL is higher.
    logging.getLogger("app.services.login").setLevel(logging.INFO)
    # These two log the full address of each WebSocket below these levels.
    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.INFO)
