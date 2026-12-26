# 0003. One runtime service, one process per pipeline, and its API

Status: accepted, 2026-12-26

## Context

One pipeline crashing must not stop another. The backend must not run inference, and should not hold
the Docker socket, which would give it control of the whole machine. Start and stop can overlap and
messages can arrive late, so calls cannot be trusted to arrive in order.

## Decision

- One long-lived container, `runtime`, runs a supervisor with an internal HTTP API on port 8080. The
  port is not published. The supervisor starts one child process per pipeline and never touches video.
- The backend owns the wanted state and the database. It renders the `nvinferserver` configuration from
  the templates in `infra/deepstream/templates/` and sends it with the start request.
- Every start has a **`run_id`**, a new UUID made by the backend. Every message about a run carries it.
- The runtime keeps its state in memory only. It never restarts a pipeline by itself.

## Rules for `run_id`

1. A start with the `run_id` the runtime already has returns its status and starts nothing.
2. A stop acts only if its `run_id` is the current run of that pipeline. Otherwise it changes nothing
   and answers `STOPPED`, which is true for that run.
3. A stop that arrives before its start wins: the later start is refused with `run_stopped`. The last
   1000 such ids are remembered until the runtime restarts.
4. The backend ignores every status or event whose `run_id` is not the pipeline's current one.
   Do not show `run_id` in the public API.

## Runtime API

Unknown request fields are refused. Errors from the rules below are `{"code": "...", "message": "..."}`
with a message that is safe to show. Malformed requests give 422 in FastAPI's own format.

### `POST /v1/pipelines`: start

Answers 202 with a status object in `STARTING`, without waiting for video.

```json
{
  "pipeline_id": 1,
  "run_id": "8cb08b90-7e90-4e24-8333-2eb3864334f9",
  "model_name": "yolox_s",
  "cameras": [{"id": 3, "rtsp_url": "rtsp://user:password@192.168.1.20:554/stream"}],
  "settings": {
    "batch_size": 1,
    "infer_interval": 0,
    "tracker_enabled": true,
    "tracker": "nvdcf",
    "output_rtsp_port": 8601,
    "width": 1280,
    "height": 720
  },
  "infer_config": "infer_config { ... }"
}
```

- The order of `cameras` is the order in the preview grid.
- `tracker` is optional: `nvdcf` (default), `nvsort` or `iou`.
- `model_name` is used in messages. The model that runs is the one in `infer_config`.
- `infer_config` is `nvinferserver` text of at most 100 kB. The only library it may name is
  `/app/libng_ds.so`; otherwise 422 `bad_config`.
- 409 `pipeline_active` (with the active `run_id`), `port_in_use`, `run_stopped`.

### `POST /v1/pipelines/{pipeline_id}/stop`

Body `{"run_id": "..."}`. Answers 200 when nothing of that run is left. The process gets 8 s to end,
then it is killed. Allow 15 s in the client. A run that already failed stays `ERROR`.

### `GET /v1/pipelines`

```json
{"runtime_instance": "5b0c...", "pipelines": [ <status>, ... ]}
```

It lists the latest run of each pipeline since the runtime started. `runtime_instance` changes when the
runtime restarts.

### `GET /health`

`{"status": "ok", "runtime_instance": "5b0c...", "engine": "deepstream"}`

### Status object

```json
{
  "pipeline_id": 1,
  "run_id": "8cb08b90-7e90-4e24-8333-2eb3864334f9",
  "state": "RUNNING",
  "last_error": null,
  "output_rtsp_port": 8601,
  "cameras": [
    {"camera_id": 3, "online": true, "reason": null, "fps": 25.0, "frames_dropped": 0},
    {"camera_id": 4, "online": false, "reason": "stream not found", "fps": 0.0, "frames_dropped": 0}
  ],
  "metrics": {"avg_inference_latency_ms": 23.5, "frames_dropped": 0, "pipeline_uptime_seconds": 61}
}
```

- `fps` and `avg_inference_latency_ms` are averages over the last 10 s. Latency is the time a batch
  spends in `nvinferserver`, including the trip to Triton. Numbers above are examples.
- `frames_dropped` counts, since the start, frames received from the camera that never left inference.
- When the state is not `RUNNING`, `fps`, latency and uptime are `null` and `online` is false.
- `reason` is one of `cannot connect`, `stream not found`, `wrong user name or password`,
  `no video received`, `the camera ended the stream`, or `null`.

## Reports from the runtime to the backend

`POST {NG_REPORT_URL}`, for example `http://backend:8000/internal/runtime/reports`. The backend answers
2xx within 2 s. Sent up to ten times a second when there is something to send, at most 500 messages each.

```json
{
  "runtime_instance": "5b0c...",
  "messages": [
    {"type": "status", "status": { <status object> }},
    {"type": "detections", "run_id": "8cb0...", "event": {
      "pipeline_id": 1, "camera_id": 3, "ts": 1798319271.772, "frame_id": 884,
      "frame_width": 1280, "frame_height": 720,
      "detections": [{"xyxy": [225.5, 2.0, 1258.5, 706.4], "score": 0.95, "class": "bus", "track_id": 40}]
    }}
  ]
}
```

- `status` comes at each change of state and once a second while a pipeline runs.
- `detections` is one event per camera and frame, also when `detections` is empty, so that a display
  can clear old boxes. `event` is the public event of the spec.
- `ts` is Unix seconds, taken when inference and tracking are done. `xyxy` is in pixels of the camera's
  own frame. `track_id` is `null` without a tracker, and starts again with every run.
- Delivery is best effort. A failed request is not repeated, and at most 5000 messages wait. Nothing may
  depend on one report arriving: see "Reconciling".

## States

| From | To | When |
|---|---|---|
| (start) | `STARTING` | the request is accepted |
| `STARTING` | `RUNNING` | the first frame of any camera has been through inference |
| `STARTING` | `ERROR` | Triton or the model fails, or no camera sends video within 25 s |
| `RUNNING` | `ERROR` | inference fails, or the process ends |
| `STARTING`, `RUNNING` | `STOPPING` > `STOPPED` | stop |

## What happens when something fails

| Failure | Result |
|---|---|
| One camera is lost, or missing at start | State stays or becomes `RUNNING`; the camera is offline after 5 s; the others go on. It is retried every 2 s. |
| All cameras are lost while running | Stays `RUNNING`, all offline, retried without end. |
| No camera at start | `ERROR`, `last_error` names each camera and its reason. |
| Triton stops | `ERROR` naming the model. The user starts again. |
| A child process dies | That pipeline becomes `ERROR`. Others are not affected. |
| The backend restarts | Pipelines go on. Reports are lost until it is back; it then reconciles. |
| The runtime restarts | All pipelines end. The runtime comes back empty; the backend sets them to `ERROR`. |

## Reconciling

The backend calls `GET /v1/pipelines` when it starts and every 5 s, and compares by `run_id`:

- A run it has as active that the runtime does not list, first seen more than 10 s ago: `ERROR`,
  "The video runtime was restarted."
- A run whose state differs: take the runtime's state.
- An active run that is not the pipeline's current one: stop it, with its own `run_id`.

If the runtime cannot be reached for 15 s, active pipelines become `ERROR`, "The video runtime cannot be
reached." The runs may still exist; the third rule removes them later.

## Passwords

Camera URLs go to the child over standard input, never into a file or a command line. `last_error` and
`reason` never contain a URL. The start request does contain passwords, so nobody may log its body.

## Evidence

Tried with a prototype of this API on the target PC: rules 1 to 3; ten starts and stops in a row; a
killed child while another pipeline went on; Triton stopped while running and before a start; one camera
lost and back, missing at start, and all missing. A search of the runtime's files for a test password
found nothing. The backend's side, including reconciling, has not been built or tried.

## Consequences

- The runtime container is the unit of GPU access. If it restarts, every pipeline stops.
- After a Triton restart, each pipeline must be started again by hand. Automatic restart can be added in
  the backend later, as a new run.
- The runtime API has no login. It is only reachable inside the Compose network.
