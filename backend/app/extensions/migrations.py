"""The tables of an extension, with a version table of their own."""

from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

_VERSIONS = "alembic_version_"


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


def without_extensions(
    connection: Connection, own: Collection[str]
) -> Callable[[str | None, str, object], bool]:
    """For `include_name` of Alembic: it must not want to drop the tables of extensions."""
    tables = inspect(connection).get_table_names()
    connection.rollback()  # otherwise Alembic would leave the commit to us
    prefixes = tuple(
        f"{table.removeprefix(_VERSIONS)}_" for table in tables if table.startswith(_VERSIONS)
    )

    def include(name: str | None, kind: str, _: object) -> bool:
        if kind != "table" or name is None or name in own:
            return True
        return not name.startswith((_VERSIONS, *prefixes))

    return include


def _version_table(name: str) -> str:
    return f"{_VERSIONS}{name}"
