"""The tables of an extension, with a version table of their own."""

from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection


def upgrade(connection: Connection, name: str, folder: Path) -> None:
    """All or nothing, as PostgreSQL can undo changes of tables. The caller commits."""
    script = ScriptDirectory(str(folder))

    def steps(revision: Any, _: Any) -> Any:
        return script._upgrade_revs("head", revision)

    with EnvironmentContext(Config(), script, fn=steps) as environment:
        environment.configure(connection=connection, version_table=_version_table(name))
        environment.run_migrations()


def is_current(connection: Connection, name: str, folder: Path) -> bool:
    context = MigrationContext.configure(connection, opts={"version_table": _version_table(name)})
    return set(context.get_current_heads()) == set(ScriptDirectory(str(folder)).get_heads())


def _version_table(name: str) -> str:
    return f"alembic_version_{name}"
