#!/bin/sh
# Lint, format, types and unit tests. Needs Python 3.12 with the dev packages of pyproject.toml, but
# no GPU, DeepStream or GStreamer.
set -eu
cd "$(dirname "$0")"

echo "== lint"
python -m ruff check .
echo "== format"
python -m ruff format --check .
echo "== types"
python -m mypy
echo "== tests"
python -m pytest
