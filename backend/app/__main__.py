"""Run the backend: the API on port 8000, and port 8001 for the video runtime.

One process on purpose: live events and metrics are in its memory.
"""

import socket

import uvicorn

from app.api.origin import INTERNAL_PORT
from app.core.config import load_settings
from app.main import create_app

PUBLIC_PORT = 8000
ANY = "0.0.0.0"  # noqa: S104 - it runs in a container, and Compose publishes only port 8000


def main() -> None:
    app = create_app(load_settings())
    config = uvicorn.Config(app, access_log=False, timeout_graceful_shutdown=5)
    sockets = [socket.create_server((ANY, port)) for port in (PUBLIC_PORT, INTERNAL_PORT)]
    uvicorn.Server(config).run(sockets=sockets)


if __name__ == "__main__":
    main()
