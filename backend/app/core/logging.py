"""JSON logs, one object per line."""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

from app.core.redact import mask_credentials

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

# Attributes passed with `extra=` that belong in the output.
_EXTRA = ("pipeline_id", "run_id", "method", "path", "status", "duration_ms")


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
        return json.dumps(
            {k: mask_credentials(v) if isinstance(v, str) else v for k, v in entry.items()}
        )


def configure_logging(level: str, *, sql: bool = False) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Not `echo=True`: that adds a second, plain text handler.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO if sql else logging.WARNING)
    # Uvicorn installs its own text handlers before it loads the app.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # Our own middleware logs requests, without the query string.
    logging.getLogger("uvicorn.access").disabled = True
