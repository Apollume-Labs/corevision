"""Bring the database up to date: python -m app.migrate"""

import logging
import re
import time
from pathlib import Path

from alembic.config import Config
from sqlalchemy.exc import OperationalError

from alembic import command
from app.core.config import load_settings
from app.core.logging import configure_logging
from app.extensions.manager import Extensions
from app.infrastructure.database import make_engine

ALEMBIC_INI = str(Path(__file__).parent.parent / "alembic.ini")

# Refusals that end by themselves. Others, such as a wrong password, need a person.
_PASSING = re.compile(r"starting up|shutting down|recovery|not yet accepting|too many")

logger = logging.getLogger(__name__)


def migrate(wait_seconds: float = 60, extensions: Extensions | None = None) -> None:
    settings = load_settings()
    configure_logging(settings.log_level, sql=settings.sql_echo)
    engine = make_engine(settings)
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            engine.connect().close()
            break
        except OperationalError as error:
            reason = str(error.orig).strip()
            if "FATAL:" in reason and not _PASSING.search(reason):
                logger.error("The database refused the connection: %s", reason)
                if "password authentication failed" in reason:
                    logger.error(
                        "The database keeps the POSTGRES_PASSWORD of its first start. Put that one "
                        "back into .env, or see README.md, 'If it does not start'"
                    )
                raise SystemExit(1) from None
            if time.monotonic() > deadline:
                logger.error("No database within %s seconds: %s", wait_seconds, reason)
                raise SystemExit(1) from None
            logger.info("Waiting for the database: %s", reason)
            time.sleep(1)
    command.upgrade(Config(ALEMBIC_INI), "head")
    logger.info("The database is up to date")
    (extensions or Extensions()).migrate(engine)
    engine.dispose()


if __name__ == "__main__":
    migrate()
