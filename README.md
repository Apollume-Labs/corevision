# Nightglass

**Detection on your own cameras, on your own computer.**

Nightglass is an open-source platform for real-time AI on live video, built by
[Apollume](https://apollume.com) and created by Zakariae Mrabet. Register your
cameras, choose a model, and manage the pipelines that connect them.

A night glass is the optical instrument sailors used to see in the dark.
This one is made for cameras.

> **Status: early development.** Everything under "What works today" has been
> run with real recorded video on one Windows 11 PC with an NVIDIA RTX 3060. It
> has not been tried with a real camera yet, on native Linux or on other
> graphics cards. See the [roadmap](docs/ROADMAP.md) for what is open.

## What works today

- Detection on live video: pick a model, start, and see boxes with names and
  scores in the browser, for one camera or several at once
- Dashboard that fits wide and narrow screens: live picture, events, cameras, models,
  pipelines and the health of every part
- Events for other software, over a WebSocket or as the latest answer over
  REST, and metrics for Prometheus
- Failures: a lost camera normally comes back by itself, and a pipeline that fails says
  why and can be started again
- Cameras: create, list, search, update and delete RTSP sources, with a real
  connection check that tells why a camera is offline
- Models: register models served by NVIDIA Triton and see whether each one is
  available
- Pipelines: group cameras with a model and settings. What an active pipeline
  uses is protected against changes
- Health checks, JSON logs, and camera passwords masked in
  answers and logs, within [limits](SECURITY.md)

## Run it

You need Docker with Compose. Clone this repository and open a terminal in its
folder. Copy the example settings and put a
password in `.env`; the file shows how to generate one:

```
cp .env.example .env
```

Then start the API and its database:

```
docker compose up --build -d
```

The database tables are created by themselves. Open the dashboard at <http://localhost:8000/>. The first
page asks for a setup code, to make your account. It is in the log:

```
docker compose logs backend
```

**You already run a version without a login?** Read [Upgrading](docs/UPGRADING.md) first. It also says how to go back.

After the login, <http://localhost:8000/openapi.json> describes the API. `API_DOCS=true` in `.env` adds a page
to read and try it, `/docs`, which [loads its script from a public server](SECURITY.md).
To run detection on video, follow [Deployment](docs/DEPLOYMENT.md) and
[Use a model](docs/MODEL_ONBOARDING.md).

To register models you also need Triton. It needs an NVIDIA GPU, and its image is
a download of about 7.5 GB that contains [software under NVIDIA's own
terms](docs/THIRD_PARTY.md). Start everything including Triton with:

```
docker compose --profile gpu up --build -d
```

Put models in `infra/triton/model_repo`, in the
[layout Triton expects](docs/ARCHITECTURE.md#6-model-integration-architecture),
and restart Triton to load them. Use `--profile gpu` with `docker compose down`
too, or set `COMPOSE_PROFILES=gpu` in `.env` and leave it out everywhere.

All ports are published on this computer only. Read [SECURITY.md](SECURITY.md) before you change that.
If you forget the password, see [Deployment](docs/DEPLOYMENT.md#the-login). `.env.example` lists all
settings.

## Documentation

- [Product spec](docs/SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Deployment](docs/DEPLOYMENT.md), including the video runtime
- [Upgrading](docs/UPGRADING.md), and how to go back
- [Use a model](docs/MODEL_ONBOARDING.md)
- [Dashboard](docs/DASHBOARD.md)
- [Damaged camera streams](docs/DAMAGED_STREAMS.md)
- [Roadmap](docs/ROADMAP.md)
- [Contributing](CONTRIBUTING.md), including how to run the tests
- [Changelog](CHANGELOG.md)
- [Third-party licences](docs/THIRD_PARTY.md)

## Name

This project was called CoreVision until December 2026. The local database
name changed with it, so a database volume created under the old name needs to
be recreated or renamed.

## License

[MIT](LICENSE)
