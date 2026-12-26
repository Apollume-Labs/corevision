from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session

from app.core.config import Settings

# Any constant works, as long as nothing else in this database uses the same number.
_CONFIGURATION_LOCK = 0x4E47


class Base(DeclarativeBase):
    pass


def make_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url.get_secret_value(),
        hide_parameters=True,  # values can hold camera passwords
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )


def lock_configuration(db: Session) -> None:
    """Let one transaction at a time change what pipelines are made of.

    Starting a pipeline, editing it and deleting its camera or model each read some rows and
    write others. One lock for all of them, held until commit, makes "check, then write" safe
    without a lock order to get wrong. Call it before reading. Never call the network while
    holding it.
    """
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CONFIGURATION_LOCK})


def violated_constraint(error: IntegrityError) -> str | None:
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None)
