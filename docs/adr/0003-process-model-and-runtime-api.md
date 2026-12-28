# 0003. One runtime service, one process per pipeline, and its API

Status: accepted, 2026-12-26. Changed the same day: `run_id` is a number, and the runtime writes the
`nvinferserver` configuration itself.

## Context

One pipeline crashing must not stop another. The backend must not run inference, and should not hold
the Docker socket, which would give it control of the whole machine. Start and stop can overlap and
messages can arrive late, so calls cannot be trusted to arrive in order.

## Decision

- One long-lived container, `runtime`, runs a supervisor with an internal HTTP API on port 8080. The
  port is not published. The supervisor starts one child process per pipeline and never touches video.
- The backend owns the wanted state and the database. It sends the pipeline's settings; the runtime
  renders the `nvinferserver` configuration from the template in `infra/deepstream/templates/`. The
  number of classes comes from the label file, which only the runtime can read, and this way no
  configuration text or library path crosses the API.
- Every start has a **`run_id`**, a number from 1 that the backend raises with each start of that
  pipeline. Every message about a run carries it.
- The runtime keeps its state in memory only. It never restarts a pipeline by itself.

## Rules for `run_id`

1. A start with the `run_id` the runtime already has returns its status and starts nothing.
2. A start with a higher `run_id` than the current one ends that run first, and then starts. The old
   run ends also when the new start is then refused for another reason, such as a busy port.
3. A start with a lower `run_id` than any start before it is refused with `run_stopped`, also when that
   newer start was refused. The refused one itself can be sent again.
4. A stop acts only if its `run_id` is the current run of that pipeline. Otherwise it changes nothing
   and answers `STOPPED`, which is true for that run.
5. A stop that arrives before its start wins: that start, and any older one, is refused with
   `run_stopped`.
6. `run_stopped` carries `"details": {"run_id": 7}`, the highest number the runtime knows for this
   pipeline. After a reset of the database the numbers begin at 1 again while the runtime remembers
   higher ones; the backend then continues above this number and those in `GET /v1/pipelines`.
7. The backend ignores every status or event whose `run_id` is not the pipeline's current one.
   Do not show `run_id` in the public API. As `track_id` starts again with each run, a new run closes
   the pipeline's event WebSockets with code 4001, "new run". One connection never carries events of
   two runs; clients connect again.

## Runtime API

Unknown request fields are refused. Errors from the rules below are `{"code": "...", "message": "..."}`
with a message that is safe to show, and sometimes `details`. Malformed requests give 422
`invalid_request` in the same form, and never repeat the input, which can hold a camera password.
Requests above 256 kB give 413 `request_too_large`.

### `POST /v1/pipelines`: start

Answers 202 with a status object in `STARTING`, without waiting for video. If an older run has to end
first, that can take 8 s, so allow 15 s in the client.

```json
{
  "pipeline_id": 1,
  "run_id": 7,
  "model": {
    "triton_model_name": "yolox_s",
    "triton_model_version": "1",
    "parser_type": "yolox",
    "labels_file": null,
    "input_shape": "640x640"
  },
  "cameras": [{"id": 3, "rtsp_url": "rtsp://user:password@192.168.1.20:554/stream"}],
  "settings": {
    "batch_size": 1,
    "infer_interval": 0,
    "threshold": 0.5,
    "tracker_enabled": true,
    "tracker": "nvdcf",
    "output_rtsp_port": 8601,
    "width": 1280,
    "height": 720
  }
}
```

- The order of `cameras` is the order in the preview grid.
- `batch_size` is the number of pictures in one request to Triton. `null` means one of each camera, or as
  many as the model takes: the runtime asks Triton for the model's `max_batch_size`. A number above that
  ends the run in `ERROR` with "The batch size 12 is too large: the model 'yolox_s' takes at most 8. ...".
- `tracker` is optional: `nvdcf` (default), `nvsort` or `iou`.
- `parser_type`, `labels_file` and `input_shape` are optional. Without them: `yolox`, the COCO names,
  640x640. `input_shape` is height x width.
- `labels_file` is the plain name of a file directly in `infra/labels`, which is mounted read-only into
  the runtime. Paths, and links that lead out of that folder, are refused.
- 409 `port_in_use`, `run_stopped`. 422 `unsupported_model` (parser type or input shape),
  `labels_not_found`, `bad_labels`. 503 `shutting_down`. After a refusal nothing of an older run is left.

### `POST /v1/pipelines/{pipeline_id}/stop`

Body `{"run_id": 7}`. Answers 200 when nothing of that run is left. The process gets 8 s to end,
then it is killed. Allow 15 s in the client. A run that already failed stays `ERROR`.

500 `stop_failed` when even killing it does not end the process, for example because it hangs in the GPU
driver. The run is then in `ERROR`, and only a restart of the runtime helps. Its `last_error` is exactly
"The video process cannot be ended. Restart the video runtime." The backend recognises this text: any
other `ERROR` of a run that is being stopped counts as stopped.

### `POST /v1/pipelines/{pipeline_id}/display`

Body `{"run_id": 7, "min_score": 0.7, "follow": {"camera_id": 3, "track_id": 40}}`. Changes at once, without
a restart, which objects are marked in the preview, for everyone who watches it. Events stay complete.
Answers 200 with the status object.

- `min_score` and `follow` can each be left out, and then stay as they are. `"follow": null` ends following.
- The followed object has thicker corners and a filled label. It is marked also when its score is below `min_score`.
- Following ends with the run, because track numbers start again. An object that has left the picture stays
  chosen: whoever chose it ends that.

- 409 `not_running` if the run is not the current one or not `RUNNING`.
- 422 `invalid_request` if `min_score` is above 1 or below the pipeline's own threshold.
- A new run starts at its threshold, and follows nothing.

### `GET /v1/pipelines`

```json
{"runtime_instance": "5b0c...", "pipelines": [ <status>, ... ]}
```

It lists the latest run of each pipeline since the runtime started, also when it has ended. `runtime_instance` changes when the
runtime restarts.

### `GET /v1/labels`

`{"classes": ["person", "bicycle"]}`, the class names in the order of the model's classes. With
`?file=<name>` those of a file in the labels folder, without it the built-in ones. Refusals are the same
as for a start: 422 `labels_not_found` and `bad_labels`.

Only the runtime reads the labels files. The backend shows the names as `classes` on a model, or `null`
when the runtime does not tell. It asks once per file, waits 2 s at most for an answer, asks for no
further file once 2 s have passed, and keeps an answer for 30 s.

### `GET /health`

`{"status": "ok", "runtime_instance": "5b0c...", "engine": "deepstream"}`

### Status object

```json
{
  "pipeline_id": 1,
  "run_id": 7,
  "state": "RUNNING",
  "last_error": null,
  "output_rtsp_port": 8601,
  "display_min_score": 0.5,
  "display_follow": null,
  "cameras": [
    {"camera_id": 3, "online": true, "reason": null, "fps": 25.0, "frames_dropped": 0},
    {"camera_id": 4, "online": false, "reason": "stream not found", "fps": 0.0, "frames_dropped": 0}
  ],
  "metrics": {"avg_inference_latency_ms": 12.3, "frames_dropped": 0, "pipeline_uptime_seconds": 61}
}
```

- `fps` and `avg_inference_latency_ms` are averages over the last 10 s. Latency is the time a batch
  spends in `nvinferserver`, including the trip to Triton. Numbers above are examples.
- `frames_dropped` counts, since the start, frames received from the camera that never left inference.
  Some are always dropped in the first seconds, while the first inference warms up, so a healthy
  pipeline does not show 0. What matters is whether the number goes on growing.
- When the state is not `RUNNING`, `fps`, latency and uptime are `null` and `online` is false.
- `display_min_score` is the lowest score of the objects that are marked in the preview. `display_follow` is the
  one that is followed, `{"camera_id": 3, "track_id": 40}`, or `null`.
- `reason` is one of `cannot connect`, `stream not found`, `wrong user name or password`,
  `no video received`, `the camera ended the stream`, `unsupported video codec`, `the camera sends on to another address`, `the camera changed its
  video codec`, `the video cannot be decoded`, `the model does not answer`, `the video decoder stopped, start the pipeline again`, or
  `null`.

## Reports from the runtime to the backend

`POST {CV_REPORT_URL}`, for example `http://backend:8001/internal/runtime/reports`. The backend answers
2xx within 2 s. Sent up to ten times a second when there is something to send, at most 500 messages and
2 MiB (2,097,152 bytes) each. The backend accepts bodies up to that size, and refuses larger ones with 413.
Ids are from 1 to 2,147,483,647. Only cameras of the reported pipeline are updated.

```json
{
  "runtime_instance": "5b0c...",
  "messages": [
    {"type": "status", "status": { <status object> }},
    {"type": "detections", "run_id": 7, "event": {
      "pipeline_id": 1, "camera_id": 3, "ts": 1798319271.772, "frame_id": 884,
      "frame_width": 1280, "frame_height": 720,
      "detections": [{"xyxy": [225.5, 2.0, 1258.5, 706.4], "score": 0.95, "class": "bus", "track_id": 40}]
    }}
  ]
}
```

- `status` comes at each change of state and once a second while a pipeline runs.
- `detections` is one event per camera and frame that has been through inference, also when it is empty,
  so that a display can clear old boxes. Frames that `infer_interval` skips give no event. `event` is the public event of the spec.
- `ts` is Unix seconds, taken when inference and tracking are done. `xyxy` is in pixels of the camera's
  own frame. `track_id` is `null` without a tracker, and starts again with every run.
- `score` always comes from the model. An object that only the tracker found has the last score that the
  model gave this track. The tracker's own confidence says how well it can follow, and is never used. A
  track without a score of the model yet is left out, of the events and of the preview, until it has one.
  The score of a track is forgotten when the track was gone for more than 100 pictures of its camera.
- Delivery is best effort. A failed request is not repeated, and at most 5000 messages or 32 MiB wait; the oldest go first. Nothing may
  depend on one report arriving: see "Reconciling".

## States

| From | To | When |
|---|---|---|
| (start) | `STARTING` | the request is accepted |
| `STARTING` | `RUNNING` | the first frame of any camera has been through inference |
| `STARTING` | `ERROR` | Triton or the model fails or is not ready within 30 s, or then no camera sends video within 25 s |
| `RUNNING` | `ERROR` | inference fails, or the process ends |
| `STARTING`, `RUNNING` | `STOPPING` > `STOPPED` | stop |

## What happens when something fails

| Failure | Result |
|---|---|
| One camera is lost, or missing at start | State stays or becomes `RUNNING`; the camera is offline after 5 s; the others go on. It is retried every 2 s. |
| All cameras are lost while running | Stays `RUNNING`, all offline, retried without end. |
| One camera sends video that cannot be decoded, or returns with another codec | Only its decoder is replaced, every 2 s if needed. The others go on. |
| A damaged stream makes a decoder hang | After 5 s without progress the camera gets a new decoder. The old one cannot be ended: it keeps its GPU memory until the pipeline stops. After three of them the camera stays offline until the pipeline is started again. |
| A damaged stream crashes the video process all the same | Only that pipeline becomes `ERROR`, and `last_error` says so. It is not started again by itself. |
| No camera at start | `ERROR`, `last_error` names each camera and its reason. |
| Triton stops | `ERROR` naming the model. The user starts again. |
| Triton takes a request but gives no answer for 15 s, or 25 s for the first one | The same. |
| Triton does not answer when a pipeline starts | `ERROR` naming the model, 30 s after the video process has loaded its plugins. Anything else that holds up the start of the graph gives the same text, so the cause can also be the GPU or its driver. |
| A child process dies, or reports nothing for 15 s (45 s for the first report) | That pipeline becomes `ERROR`. Others are not affected. |
| The backend restarts | Pipelines go on. Reports are lost until it is back; it then reconciles. |
| The runtime restarts or crashes | All pipelines end: a child stops when its supervisor is gone. The runtime comes back empty; the backend sets them to `ERROR`. |

## Reconciling

The backend calls `GET /v1/pipelines` when it starts and every 5 s, and compares by `run_id`:

- A run it has as active that the runtime does not list, first seen more than 10 s ago: `ERROR`,
  "The video runtime was restarted."
- A run whose state differs: take the runtime's state. The one exception is under `stop` above.
- An active run that is not the pipeline's current one: stop it, with its own `run_id`.

If the runtime cannot be reached for 15 s, active pipelines that the backend has seen for as long become
`ERROR`, "The video runtime cannot be reached." The runs may still exist; the third rule removes them later.

## Passwords

Camera URLs go to the child over standard input, never into a file or a command line. `last_error` and
`reason` never contain a URL. The start request does contain passwords, so nobody may log its body.

## Evidence

Tried on the target PC with a prototype of this API, before the change above: the same start twice, a
stop for another run, a stop before its start; ten starts and stops in a row; a
killed child while another pipeline went on; Triton stopped while running and before a start; one camera
lost and back, missing at start, and all missing. A search of the runtime's files for a test password
found nothing.

The rules above are covered by unit tests with child processes that only pretend to handle video
(`runtime/tests`). The runtime has also run with recorded
video, Triton and DeepStream on an RTX 3060, without the backend (`runtime/smoke.py`).

The backend's side is covered by its own tests (`backend/tests`). It was also run as a real process with
the real supervisor, both outside containers, and with a child process that only pretends to handle
video: start, events, a killed backend, ten restarts in a row, and a runtime that restarts or stays away
behaved as described here. Later, all services ran together with recorded
video, DeepStream and Triton, and the same failures were caused there.

## Consequences

- The runtime container is the unit of GPU access. If it restarts, every pipeline stops.
- After a Triton restart, each pipeline must be started again by hand. Automatic restart can be added in
  the backend later, as a new run.
- The runtime API has no login. It is only reachable inside the Compose network.
