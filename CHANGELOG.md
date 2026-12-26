# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Cameras are checked over RTSP when they are saved or their address changes, and on request with
  `POST /cameras/{id}/check`. The API shows `status`, `status_reason` and `checked_at`.
- Models show whether Triton can serve them: `available`, `missing` or `error`.
- `POST /pipelines/{id}/restart`, `last_error`, and `missing` for deleted cameras or models.
- Output ports are unique, and assigned from a configurable range when not given.
- `/health/live` and `/health/ready`.
- One JSON shape for every error, request ids, and JSON logs.
- Page limits (`limit`, `offset`) on all lists, 100 items by default.
- Settings from the environment, checked at startup.

### Changed

- Starting a pipeline no longer pretends: without a video runtime it fails with
  `runtime_unavailable` and the pipeline is in `ERROR`. Pipelines recorded as running by earlier
  versions become `STOPPED`.
- Cameras, models and pipelines cannot be changed or deleted in a way that breaks an active pipeline.
- Input is validated, and unknown fields are refused.
- Migrations run by themselves before the API starts.
- `DATABASE_URL` is required and Compose needs `POSTGRES_PASSWORD` in `.env`. An existing database
  volume keeps the password it was created with.
- Triton starts only with `docker compose --profile gpu up`.
- Every port is published on 127.0.0.1 only.

### Security

- Camera passwords are masked in responses, errors and logs.
- Requests from foreign web pages and host names are refused (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS`).
- The backend only contacts cameras in `CAMERA_ALLOWED_NETWORKS`.
- No password is stored in the repository, and the backend container does not run as root.
