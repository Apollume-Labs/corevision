"""Run the backend: the API on port 8000, and port 8001 for the video runtime.

One process on purpose: live events and metrics are in its memory.
"""

import logging
import socket

import uvicorn

from app.api.origin import INTERNAL_PORT
from app.core.config import load_settings
from app.main import create_app

logger = logging.getLogger(__name__)

PUBLIC_PORT = 8000
ANY = "0.0.0.0"  # noqa: S104 - it runs in a container, and Compose publishes only port 8000


def main() -> None:
    app = create_app(load_settings())
    sockets = [_listen(port) for port in (PUBLIC_PORT, INTERNAL_PORT)]
    # Without log_config, Uvicorn would put its own text handlers in place of ours.
    config = uvicorn.Config(app, log_config=None, access_log=False, timeout_graceful_shutdown=5)
    uvicorn.Server(config).run(sockets=sockets)


def _listen(port: int) -> socket.socket:
    try:
        listener = socket.create_server((ANY, port))
    except OSError as error:
        logger.error("Cannot listen on port %d: %s", port, error)
        raise SystemExit(1) from None
    logger.info("Listening on port %d", port)
    return listener


if __name__ == "__main__":
    main()
