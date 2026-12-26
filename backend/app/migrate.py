"""Bring the database up to date: python -m app.migrate"""

import logging
import time
from pathlib import Path

from alembic.config import Config
from sqlalchemy.exc import OperationalError

from alembic import command
from app.core.config import load_settings
from app.core.logging import configure_logging
from app.infrastructure.database import make_engine

ALEMBIC_INI = str(Path(__file__).parent.parent / "alembic.ini")

logger = logging.getLogger(__name__)


def migrate(wait_seconds: float = 60) -> None:
    settings = load_settings()
    configure_logging(settings.log_level, sql=settings.sql_echo)
    engine = make_engine(settings)
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            engine.connect().close()
            break
        except OperationalError:
            if time.monotonic() > deadline:
                logger.error("The database did not answer within %s seconds", wait_seconds)
                raise SystemExit(1) from None
            logger.info("Waiting for the database")
            time.sleep(1)
    engine.dispose()
    command.upgrade(Config(ALEMBIC_INI), "head")
    logger.info("The database is up to date")


if __name__ == "__main__":
    migrate()
