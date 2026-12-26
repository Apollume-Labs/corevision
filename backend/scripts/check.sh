#!/bin/sh
# Everything a change must pass. Needs DATABASE_URL to point at an empty Postgres database.
set -eu

echo "== lint"
ruff check .
echo "== format"
ruff format --check .
echo "== types"
mypy
echo "== migrations"
python -m app.migrate
alembic check
alembic downgrade base
echo "== tests"
pytest
