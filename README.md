# CoreVision

**Detection on your own cameras, on your own computer.**

CoreVision is an open-source platform for real-time AI on live video, built by
[Apollume](https://apollume.com) and created by Zakariae Mrabet. Register your
cameras, bring a model, and connect them in a scenario. What the model sees is on the
live page at once, and your own program gets it too.

> **Status: early development.** Everything under "What works today" has been
> run with real recorded video on one Windows 11 PC with an NVIDIA RTX 3060. It
> has not been tried with a real camera yet, on native Linux or on other
> graphics cards. See the [roadmap](docs/ROADMAP.md) for what is open.

## What works today

- Detection on live video: pick a model, start, and see every object marked with its name and
  score in the browser, for one camera or several at once
- Follow one object: it is marked in the picture for everybody who watches
- Dashboard in dark and light, for a computer and a phone: an overview of all scenarios, the live
  picture, events on a timeline, cameras, models, and the health of every part
- Events for other software, over a WebSocket or as the latest answer over
  REST, and metrics for Prometheus
- Failures: a lost camera normally comes back by itself, and a pipeline that fails says
  why and can be started again
- Cameras: create, list, search, update and delete RTSP sources, with a real
  connection check that tells why a camera is offline
- Models: register models served by NVIDIA Triton and see whether each one is
  available. A model whose classes do not fit its names is not added
- Scenarios, called pipelines in the API: group cameras with a model and settings. What an active pipeline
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
page asks for a setup code, to make your account. It is in the log. Each start writes a new one, so use the
last:

```
docker compose logs backend
```

Is the page not there? See [If it does not start](#if-it-does-not-start).

**You already run an earlier version, or one called Nightglass?** Read [Upgrading](docs/UPGRADING.md) first. It also says how to go back.

After the login, <http://localhost:8000/openapi.json> describes the API. `API_DOCS=true` in `.env` adds a page
to read and try it, `/docs`, which [loads its script from a public server](SECURITY.md).
To run detection on video, follow [Deployment](docs/DEPLOYMENT.md) and
[Use a model](docs/MODEL_ONBOARDING.md).

To register models and run pipelines you need an NVIDIA GPU and two large images from NVIDIA:

| Image | Download | On disk |
|---|---|---|
| Triton, runs the models | 7.5 GB | 20.5 GB |
| DeepStream, the base of the video runtime | 9.8 GB | 27 GB |

Both contain [software under NVIDIA's own terms](docs/THIRD_PARTY.md). The licence of DeepStream is not an open-source
one: it allows use on NVIDIA GPUs only, and not where a failure could cause injury or death. The
runtime image is built on your computer; do not push it to a registry. Start everything with:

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

### If it does not start

The first step prepares the database, and its log says what is wrong, also for a wrong value in `.env`:

```
docker compose logs migrate
```

**"password authentication failed"**: the database keeps the password it was first made with, so the one in
`.env` has changed since. There are two ways out:

- Put the old password back into `.env` and start again.
- Only if you need nothing that is stored: `docker compose down -v`, or `docker compose --profile gpu down -v`
  if you started with that profile. Then start again. **This deletes everything**: all cameras with their
  passwords, models, pipelines, the account and the API tokens. It cannot be undone.

**A port is already in use**: Docker says which one. Choose another in `.env`, for example
`PUBLISHED_DASHBOARD_PORT=9000`, and open that one in the browser. Only 8189, for live video, cannot be
changed there.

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

For some time in December 2026 this project was called Nightglass. The database has the new name too, so
[Upgrading](docs/UPGRADING.md) says how to take your data along.

## License

[MIT](LICENSE)
