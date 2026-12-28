# CoreVision v1 roadmap

Ordered backlog for v1. An item marked **planned** is not finished, or has
not been seen working on the full stack. An item marked **done** was
run and seen working, by its tests or on the real Compose stack. **Works** means the
same, except for the point named as open.
"§" refers to [SPEC.md](SPEC.md), "Arch §" to [ARCHITECTURE.md](ARCHITECTURE.md).
API paths are relative to `/api/v1` unless noted. "Active" means a pipeline in
`STARTING`, `RUNNING` or `STOPPING`. Time limits are v1 targets, not measurements.

## Decisions where the spec is unclear

| # | Question | Decision for v1 |
|---|---|---|
| D1 | Event ids are `"pipe-01"` (§6.2), stored ids are integers | Integer ids everywhere, events included. The strings in the spec are only examples. |
| D2 | §9 has no API prefix, the code uses `/api/v1` | Resources under `/api/v1`. `/health`, `/metrics` and `/ws/...` stay at the root. |
| D3 | §5.1 asks for a probe on create, but not what a failed probe does | Malformed URL: 422, not saved. Unreachable camera: saved (201) with status `offline` and a reason. Same when the URL is updated. |
| D4 | §5.3 allows start from `CREATED`/`STOPPED` only, so `ERROR` is a dead end | Start is also allowed from `ERROR`. Stop is also allowed from `STARTING`. |
| D5 | Restart is in §5.3 but not in §9 | Add `POST /pipelines/{id}/restart`. Keep the existing GET, PATCH and DELETE by id. |
| D6 | Delete rules mention only a "running" pipeline (§5.1, §5.2) | They cover every active pipeline. Deleting a camera or model used by an inactive one is allowed; starting that pipeline then returns 409 naming what is missing. |
| D7 | Disabled cameras and edits during a run are not covered | Starting with a disabled camera, disabling or re-addressing a camera in use, and editing an active pipeline all return 409. |
| D8 | `ts` is in whole seconds, too coarse for video; Arch §7 omits `frame_id` | `ts` is Unix seconds with a fractional part. `frame_id` is required. |
| D9 | The coordinate space of `xyxy` is not defined | Pixels of that camera's source frame. Events also carry `frame_width` and `frame_height`. |
| D10 | One preview per pipeline (§6.1), but 1..N cameras | One stream at `/live`, cameras tiled in a grid in `camera_ids` order. |
| D11 | Browsers cannot play RTSP, and the first plan only showed its URL | Keep RTSP out and add a preview a browser can play without a plugin. |
| D12 | Port rules are missing for `output_rtsp_port` | One port belongs to one pipeline, active or not. Auto-assign takes the lowest free port in a configurable range. |
| D13 | Metrics are "approx", with no window or idle behaviour | FPS and latency average the last 10 s; `frames_dropped` counts since start. When not running: live values are `null`, `last_error` is kept. |
| D14 | Runtime "per pipeline or reused" (§10) | Isolation is required: one pipeline crashing must not stop another. |
| D15 | DeepStream and Triton are the spec design | Criteria below describe behaviour, not the engine. A different engine requires a spec update first. Inference stays outside the API process (Arch §3.1). |
| D16 | Local token is "optional" (§2) | Replaced by a required login and API tokens, see [ADR 0006](adr/0006-login.md). Ports are published on 127.0.0.1 only. |

## A. Solid base

- **A1. Typed settings from the environment** (done; §10). One documented place to configure CoreVision, with clear errors.
  - With `DATABASE_URL` unset, the backend exits non-zero and names the variable.
  - An invalid value (for example `TRITON_GRPC_PORT=abc`) stops startup and names the variable.
  - `.env.example` lists every setting; a search for `os.getenv` in `backend/app` finds nothing outside the settings module.
- **A2. No hard-coded secrets, local ports only** (done; §10). A default install does not expose cameras or the database.
  - No password is present in tracked files, including `docker-compose.yml` and `alembic.ini`; `git ls-files .env` prints nothing.
  - Compose without a database password fails with a message naming the variable.
  - `docker compose ps` shows every published port on 127.0.0.1.
- **A3. Migrations run in the container** (done; §10). `docker compose up` is enough, with no manual database step.
  - From an empty volume, `GET /cameras` returns 200 and `[]` with no other command.
  - A second start applies nothing and keeps existing data.
  - If the database is not ready, the backend waits up to 60 s; if a migration fails, it exits non-zero and does not serve the API.
- **A4. Structured errors** (done; §7.1). Users and the dashboard see what went wrong and what to do.
  - Every 4xx/5xx has the same JSON shape: `code`, `message`, `details`, `request_id`.
  - With Postgres stopped, API calls return 503, without a stack trace or SQL.
  - With Triton stopped, `GET /health/triton` returns 503 and `GET /health` still returns 200.
- **A5. Structured logs without credentials** (done; §5.1, §7.1). Problems can be traced without leaking camera passwords.
  - Logs are one JSON object per line with time, level and message, plus `request_id` or `pipeline_id` when relevant.
  - After creating, probing, starting and failing a camera with `rtsp://user:S3cretX@host/s`, `docker compose logs | grep S3cretX` finds nothing. SQL parameter logging is off by default.
  - API responses, including 422 errors and `last_error`, show `rtsp://user:***@host/s`.
  - Sending the masked URL back in a PATCH keeps the stored password.
  - Generated files that hold credentials are git-ignored.
- **A6. Input validation** (done; §5.1, §5.2, §5.3). Mistakes are caught when typed, not when a pipeline starts.
  - Camera URL: `http://x`, `rtsp://` and an empty string return 422 naming `rtsp_url`.
  - Pipeline: empty or duplicate `camera_ids`, `threshold` outside 0..1, `batch_size` < 1, `infer_interval` < 0, a non-positive size or a port outside 1024..65535 return 422, on create and on PATCH.
  - Model: a `task` other than `detector`, or an `input_shape` not like `640x640`, returns 422.
- **A7. Camera connection check** (done; §5.1, D3). Users know at once whether a camera can be reached.
  - A reachable test stream is saved with status `online`.
  - An unreachable host is saved with status `offline`; the request ends within 10 s.
  - Wrong credentials give a reason different from an unreachable host.
  - Changing `rtsp_url` checks again; changing only the name does not.
- **A8. Delete and edit rules** (done; §5.1, §5.2, D6, D7). Nobody breaks a running pipeline by accident.
  - Deleting a camera, model or pipeline that is active or in use by an active pipeline returns 409 naming the pipeline.
  - The same delete returns 204 once the pipeline is stopped.
  - PATCH on an active pipeline returns 409 and changes nothing.
- **A9. Model status** (done; §5.2). Users see which models are usable before starting.
  - `GET /models` gives each model a status: `available`, `missing` or `error`.
  - Removing a model from Triton changes it to `missing`; stopping Triton changes it to `error`, and the list still returns 200.
  - Registering an unknown model returns 404; with Triton down it returns 503.
- **A10. Tests on real Postgres** (done; §5). Changes do not silently break the API.
  - One documented command runs the suite in containers, on Postgres with the real migrations, not SQLite.
  - Tests cover each rule in A4 to A9, and run without a GPU.
  - A test fails if the models and the migrations differ.
- **A11. Lint, types and CI** (planned: the checks pass locally, CI has not run on a pull request yet; no spec section). Contributors get the same checks locally and on a pull request.
  - Documented commands for lint, format and type checks exit 0.
  - CI runs these, the tests and the image build on each pull request; a failing test fails the job.
- **A12. Community files** (done; §1). People know how to use, contribute and report a security problem.
  - `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, and issue and pull request templates exist.
  - Following the README on a clean clone gives a working API.
  - Third-party licences are listed, with those that are not MIT-compatible marked. No such component or model is shipped or required by default.

## B. A pipeline that really runs

- **B1. Repeatable test stream** (done; §6.1). Anyone can try CoreVision without owning a camera.
  - One documented command serves a looping RTSP stream containing known objects.
  - The stream can be stopped and restarted alone, to test failures.
  - The video and default model have a recorded source and an MIT-compatible licence.
- **B2. Start runs detection** (done; §5.3, §7.2). Pressing start gives real detections.
  - Start returns within 2 s with `STARTING`; `RUNNING` appears only after a first frame has been processed.
  - The known objects in the test stream are detected with the expected class.
  - Raising `threshold` removes lower scores; `tracker_enabled` gives a `track_id` that stays the same for an object in continuous view.
  - Two start requests at once create one run; the other returns 409.
- **B3. Live events and latest detections** (done; §6.2, D1, D8, D9). Other software can react to what cameras see.
  - A client on `/ws/pipelines/{id}/events` receives events matching the §6.2 schema with D1, D8 and D9 applied.
  - `GET /pipelines/{id}/detections/latest` returns the latest event per camera, or an empty list before the first.
  - A slow or disconnected client does not delay other clients or the pipeline.
  - An unknown pipeline returns 404 over REST and closes the WebSocket with a reason.
- **B4. Annotated preview** (works; open: Firefox, Chrome itself, and HLS in a browser; §6.1, D10, D11). Users see that detection is right.
  - `rtsp://127.0.0.1:<port>/live` plays with boxes, class names and scores.
  - The browser preview plays in current Chrome and Firefox without a plugin.
  - With 1 to 4 cameras on one GPU, every camera is visible.
- **B5. Clean stop and restart** (done; §5.3, D5). Stopping really frees the GPU and the port.
  - Stop goes through `STOPPING` to `STOPPED` within 15 s, by force if needed.
  - After stop, no runtime process or container for it remains and its port is free.
  - Restart returns to `RUNNING` with the same settings; ten restarts in a row leave no leftovers.
- **B6. Clear start failures** (works; open: a start on a computer without a usable GPU; §5.2, §5.3, D4). A failed start explains itself and can be retried.
  - Model missing in Triton, or Triton down: `ERROR` at most 30 s after the video process has loaded its plugins, and `last_error` names the model or Triton.
  - GPU unavailable, or a runtime crash: `ERROR` with a readable reason, and nothing left running.
  - After fixing the cause, start works from `ERROR` without recreating the pipeline.
  - Killing one pipeline's runtime sets it to `ERROR` within 15 s; another pipeline keeps sending events.
- **B7. Cameras that fail or come back** (done; §5.1, §5.3). One bad camera does not stop the others.
  - All cameras offline at start: `ERROR` within 30 s, naming each camera.
  - One of two offline at start: `RUNNING`, that camera shown `offline`, the other sending events.
  - Stream drops mid-run: the camera shows `offline` within 15 s, the pipeline stays `RUNNING` and keeps retrying.
  - When the stream returns, events resume within 30 s without user action.
- **B8. Backend restart during a run** (done; §7.1). The state shown is always the real one.
  - After `docker compose restart backend` or a kill, each pipeline's state is correct within 30 s: `RUNNING` with events arriving, or `ERROR` saying it was interrupted.
  - No pipeline stays in `STARTING` or `STOPPING` for more than 60 s.
  - No runtime is left without a matching pipeline, and stop still works.
- **B9. Output ports** (done; §5.3, D12). Two pipelines never fight over one port.
  - Creating or editing a pipeline with another pipeline's port returns 409 naming that pipeline.
  - Two simultaneous creates without a port get different ports.
  - A port taken by another program gives `ERROR` with the port number.
  - When the range is full, create returns 409 saying so.
- **B10. Metrics** (done; §6.3, D13). Users see whether the PC keeps up.
  - `GET /pipelines/{id}/metrics` returns the five §6.3 fields, with FPS per camera.
  - For a 60 s run, reported FPS is within 10% of the event rate at `infer_interval=0`.
  - Uptime resets on restart; an offline camera reports 0 FPS.
  - `GET /metrics` parses as Prometheus text and contains no camera URLs.

## C. Dark dashboard

- **C1. App shell and health** (works; open: a full pass by keyboard and a measured contrast on every page). One page shows whether everything works.
  - One Compose command serves it on 127.0.0.1, on a port other than 3000, 3001 and 9090.
  - API, database and Triton health are shown; stopping Triton changes its state within 15 s.
  - If the backend is down, the page says so and recovers without a reload.
  - Dark theme with WCAG AA text contrast, usable by keyboard and at 1280 px and 390 px wide.
- **C2. Cameras and models** (works; open: adding and deleting a model by hand on the full stack; §5.1, §5.2). Users set up without using the API.
  - Add, edit, search, enable, disable and delete cameras; register and delete models; see each status.
  - API errors appear next to the field or action, in plain words.
  - Passwords are never shown, including in the page source and network responses.
- **C3. Pipelines** (works; open: copying the video address and opening it in a player; §5.3). Users control runs and understand failures.
  - Create, start, stop, restart and delete; the state updates within 3 s without a reload.
  - Actions that are not allowed in the current state are disabled; deletes ask for confirmation.
  - `ERROR` shows `last_error` and a retry button; the RTSP URL can be copied.
- **C4. Live preview and metrics** (works; open: full screen in an ordinary browser; §6.1, §6.3). Users watch cameras with boxes in the browser.
  - The preview of a running pipeline shows a picture with boxes within 5 s of opening.
  - An offline camera is labelled offline, not shown as a frozen live picture.
  - FPS, latency, dropped frames and uptime match the API.
- **C5. Events** (works; open: 30 minutes with the page open, and going on by itself after the backend was away; §6.2). Users see what was detected, where and when.
  - New events appear live with time, camera, class and score, and can be filtered by camera and class.
  - After a lost connection, the list says so and reconnects by itself.
  - After 30 minutes of events the page still responds, and the list length is capped.

## Out of scope for v1

- Training and dataset tools, Kubernetes, several hosts, multi-GPU scheduling (§2, Arch §9)
- Several user accounts and roles. There is one account and API tokens, see [ADR 0006](adr/0006-login.md)
- Access from other machines without a proxy that you set up, see [Deployment](DEPLOYMENT.md#the-login)
- Rules, zones, counting, alerts and reports: planned as a separate paid extension, see below
- Event history in a database, JSONL export, video recording and playback
- Sources other than RTSP; models other than bounding-box detectors; several models in one pipeline
- Audio, camera control (PTZ), ONVIF discovery, and face or licence plate recognition
- Encrypting stored camera passwords: they are masked in output, but readable by anyone with database access

## After v1: a paid extension with rules for any object

Everything in this repository is free and stays under the MIT licence. The features below are planned as a
separate extension that Apollume offers with setup and support. It is not released yet, and its code will not
be in this repository. CoreVision works without it. Rules work for every class the chosen model knows.

- **D1. Zones and lines** (planned). Draw areas and lines on a camera's picture and choose the classes.
- **D2. Counting** (planned). Count objects in a zone or crossing a line, with the direction for lines.
- **D3. Alerts** (planned). Send a webhook when a rule matches, with a limit on how often.
- **D4. Reports** (planned). A daily report per rule, with CSV export. Stores counts and times, no pictures.

Not planned: recognising faces, reading number plates, or identifying people in any other way.
