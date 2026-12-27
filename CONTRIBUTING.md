# Contributing

Thank you for helping. For anything larger than a small fix, open an issue first
so we can agree on the approach. The plan is in [docs/ROADMAP.md](docs/ROADMAP.md).

## Run the checks

The backend checks need only Docker. The command is the same on Windows, Linux and macOS, and in CI:

```
docker compose -f compose.test.yml up --build --abort-on-container-exit --exit-code-from checks
```

It runs lint and format (Ruff), types (mypy, strict), the migrations up and down,
and the tests on a real Postgres that is thrown away. No GPU is needed. Clean up with:

```
docker compose -f compose.test.yml down
```

CI also checks the video runtime with `sh runtime/check.sh`, see [Deployment](docs/DEPLOYMENT.md), and the
dashboard with `node --test backend/tests/dashboard/*.test.js` (Node 24).

One step alone, for example the formatter writing to your files or some of the tests:

```
docker compose -f compose.test.yml run --rm -v ./backend:/app checks ruff format .
docker compose -f compose.test.yml run --rm -v ./backend:/app checks pytest tests/test_cameras.py
```

## Rules

- Write a test that fails without your change.
- Change the database only through a new Alembic migration in `backend/alembic/versions`,
  and keep existing data. A test compares the migrations with the models.
- Only `begin_run`, `transition` and `report_failure` in `app/services/pipeline_state.py` change a
  pipeline's state.
- What the runtime reports often, such as detections and metrics, stays in memory
  (`app/services/live.py`). Write to the database only when a state changes.
- Call `lock_configuration` before reading what you check when you change what pipelines use.
- Report problems with the exceptions in `app/core/errors.py`. Their codes are part of the API.
- Return camera addresses through `mask_url`, and put text that can contain one through
  `mask_credentials`. The log does the latter by itself.
- Add a setting in `app/core/config.py`, `.env.example` and `docker-compose.yml`.
- Add a dependency only when it is really needed and its licence is compatible with MIT, and list
  it in [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md). After editing `pyproject.toml`, update the lock:
  `docker compose -f compose.test.yml run --rm -v ./backend:/app checks uv lock`
- Use [conventional commits](https://www.conventionalcommits.org): `feat:`, `fix:`, `docs:`.

By contributing you agree that your work is published under the [MIT licence](LICENSE).
