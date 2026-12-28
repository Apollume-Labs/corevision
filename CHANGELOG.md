# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

**Before you upgrade, read [Upgrading](docs/UPGRADING.md).** Everything now needs a login, other programs need an API token,
RTSP is not published any more, and the database has a new name, so your data has to be taken along.

### Added

- A login with one account, sessions and API tokens, see [ADR 0006](docs/adr/0006-login.md). The first page
  asks for a setup code from the log. `python -m app.reset_login` helps when the password is forgotten.
- Extensions: installed Python packages can add tables, API routes, metrics and dashboard pages, see
  [ADR 0005](docs/adr/0005-extensions.md). `GET /extensions` lists them.
- Pipelines run in the video runtime. Their state follows it, also after the backend or the runtime
  restarted.
- Live detections: the WebSocket `/ws/pipelines/{id}/events` and
  `GET /pipelines/{id}/detections/latest`.
- `GET /pipelines/{id}/metrics`, and `/metrics` for Prometheus.
- Models show the `classes` they can detect.
- `PUT /pipelines/{id}/display` changes which objects are marked in the preview, and which one is followed.
- The dashboard at `/`: an overview with a picture of every scenario, a live page with the object that is
  followed and what was in view in the last minutes, events on a timeline, a page to connect a program, a search with
  Ctrl K, a dark and a light look, and pages for a phone.
- `POST /models/check` compares the classes of a model in Triton with the names in its labels file.
- `/health/ready` reports the video runtime.
- Cameras are checked over RTSP when they are saved or their address changes, and on request with
  `POST /cameras/{id}/check`. The API shows `status`, `status_reason` and `checked_at`.
- Models show whether Triton can serve them: `available`, `missing` or `error`.
- `POST /pipelines/{id}/restart`, `last_error`, and `missing` for deleted cameras or models.
- Output ports are unique, and assigned from a configurable range when not given.
- `/health/live` and `/health/ready`.
- One JSON shape for every error, request ids, and JSON logs.
- Page limits (`limit`, `offset`) on all lists, 100 items by default.
- Settings from the environment, checked at startup.
- The ports on this computer can be changed in `.env`: `PUBLISHED_DASHBOARD_PORT`, `PUBLISHED_POSTGRES_PORT`,
  `PUBLISHED_TRITON_GRPC_PORT` and `PUBLISHED_TRITON_HTTP_PORT`.
- The README says what to do when CoreVision does not start, and how large both NVIDIA images are.

### Changed

- The name is CoreVision again, after some time as Nightglass. Metrics begin with `corevision_`, new API tokens with `cv_`.
  Containers, images and the database have the new name, see [Upgrading](docs/UPGRADING.md).
- Objects in the preview are marked at their four corners, not with a whole frame.
- A model whose number of classes is known and differs from its names is refused with `classes_do_not_match`.
- Everything except `/health`, `/health/live` and the login needs a login or a token, also `/metrics`.
  `/health/ready` shows the version, `/health` no longer does.
- Browsers get previews from the backend at `/preview/{pipeline_id}/`. Ports 8888, 8889 and 8601 to 8620 are not
  published any more; `compose.rtsp.yml` publishes the last ones, which are RTSP without a login. `PREVIEW_WEBRTC_URL`, `PREVIEW_HLS_URL` and
  `PREVIEW_ORIGINS` are gone.
- Starting a pipeline no longer pretends: when the video runtime cannot be reached it fails with
  `runtime_unavailable` and the pipeline is in `ERROR`. Pipelines recorded as running by earlier
  versions become `STOPPED`.
- Cameras, models and pipelines cannot be changed or deleted in a way that breaks an active pipeline.
- `batch_size` is `null` when it is automatic: one picture per camera, or as many as the model takes.
- `labels_file` must be a plain file name.
- Output ports are assigned from 8601 to 8620. Existing pipelines keep theirs; give those outside this
  range a new one, because Compose publishes no others.
- Input is validated, and unknown fields are refused.
- Migrations run by themselves before the API starts.
- `DATABASE_URL` is required and Compose needs `POSTGRES_PASSWORD` in `.env`. An existing database
  volume keeps the password it was created with.
- Triton starts only with `docker compose --profile gpu up`.
- Every port is published on 127.0.0.1 only.
- The page `/docs` is off unless `API_DOCS=true`, and `/redoc` is gone. `/openapi.json` stays.
- An `@` in the database password is refused at startup. Before, a part of the password could get into the log.
- Without Triton or the video runtime, the dashboard says that they need an NVIDIA graphics card and
  `--profile gpu`. A refused setup code says that only the newest one counts.
- Cameras with `rtsps://` and a self-signed certificate play. Before, they passed the connection check, but a pipeline
  could not connect to them. Without a port in the address, a pipeline now uses 322, as the check does.
- A pipeline does not follow a camera that sends on to another address, as the connection check does not either.
- A page that is closed or loaded again gives its live picture back at once.
- Loading the dashboard again many times no longer ends the live picture in another tab, unless it happens so fast
  that the media service has not noticed yet that the earlier pictures were left.

### Security

- Camera passwords are masked in responses, errors and logs.
- Requests from foreign web pages and host names are refused (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS`).
- The backend only contacts cameras in `CAMERA_ALLOWED_NETWORKS`.
- No password is stored in the repository, and the backend container does not run as root.
