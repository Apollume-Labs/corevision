# Nightglass

**See everything. Miss nothing.**

Nightglass is an open-source platform for real-time AI on live video, built by
[Apollume](https://apollume.com) and created by Zakariae Mrabet. Register your
cameras, choose a model, and manage the pipelines that connect them.

A night glass is the optical instrument sailors used to see in the dark.
This one is made for cameras.

> **Status: early development.** The control API below works today. Starting a
> pipeline currently records its state only: the video runtime that decodes
> streams and runs detection is not built yet. See the [spec](docs/SPEC.md) for
> what is planned.

## What works today

- Cameras: create, list, search, update and delete RTSP sources
- Models: register models served by NVIDIA Triton, after checking they exist
- Pipelines: group cameras with a model and settings, and track their state
- Health checks for the API and for Triton

## Run it

You need Docker with Compose. The first start downloads the Triton image,
which is several gigabytes.

```bash
mkdir -p infra/triton/model_repo
docker compose up --build -d
```

The API documentation is then at <http://localhost:8000/docs>.

Create the database tables once, from `backend/` with the packages in
`requirements.txt` installed:

```bash
alembic upgrade head
```

The database password in `docker-compose.yml` is for local development. Change
it before you expose Nightglass to a network.

## Documentation

- [Product spec](docs/SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)

## Name

This project was called CoreVision until December 2026. The local database
name changed with it, so a database volume created under the old name needs to
be recreated or renamed.

## License

[MIT](LICENSE)
