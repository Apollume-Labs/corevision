# Deployment

## The video runtime

> All services have run together on a real GPU with recorded video, once for one hour, and with
> failures caused on purpose. They have not been run for days.

It needs a 64-bit x86 computer with an NVIDIA GPU, a current driver, and Docker with access to the GPU:
Docker Desktop on Windows, or the NVIDIA Container Toolkit on Linux. It was developed on Windows 11
with an RTX 3060; native Linux has not been tried. The images contain
[software under NVIDIA's own terms](THIRD_PARTY.md) and are large downloads.

```
docker compose -f compose.assets.yml run --rm model
docker compose --profile gpu up --build -d
```

To try it without a camera, add the sample clip and the demo camera:

```
docker compose -f compose.assets.yml run --rm clip
docker compose --profile gpu --profile demo up --build -d
```

and use `rtsp://demo-camera:8554/cam-1`, up to `cam-8`, as camera addresses. Then open
<http://localhost:8000/>, register the model `yolox_s` with parser type `yolox`, add the camera, create
a pipeline and start it. These exact steps with `yolox_s` have not been run as a whole; the pipelines
were tested with the TensorRT version of the same model.

| Service | Profile | Published on 127.0.0.1 |
|---|---|---|
| `runtime` | `gpu` | 8601-8620, `rtsp://127.0.0.1:<port>/live`, one port per pipeline |
| `media` | `gpu` | 8889 WebRTC, 8189 its video, 8888 HLS |
| `triton` | `gpu` | 8001 gRPC, 8002 HTTP |
| `demo-camera` | `demo` | nothing |

Open `http://127.0.0.1:8889/live/8601/` in a browser to watch the pipeline with output port 8601.

- The runtime's own API on port 8080 has no login. **Do not publish it.** The backend reaches it inside
  the Compose network.
- Previews have no login either. Everyone who reaches the ports sees the cameras.
- Web pages other than `http://localhost:8000` and `http://127.0.0.1:8000` cannot read previews. Set
  `PREVIEW_ORIGINS` in `.env` to a comma-separated list to change that.
- Port 8189 must have the same number inside and outside the container, because the browser is told
  the inside one.
- Logs are JSON, one object per line: `docker compose logs runtime`. What a video process prints is in
  there with its `pipeline_id` and `run_id`, without camera passwords, at most 200 lines per run and
  the last 20 when it fails.
- "Pictures skipped" (`frames_dropped`) counts from the start of a run. A few seconds of video are always
  skipped at the start, while the model warms up. If the number goes on growing, the PC is too busy:
  other programs that move much memory slow the detection down, even when the graphics card is not
  full. Close them, use fewer cameras, or check fewer pictures, see the next point.
- Every picture of every camera is checked unless you change that, and with many cameras it can be too
  much for the graphics card: the pipeline starts, but runs slowly and skips pictures all the time. Then set
  "Pictures to skip" (`infer_interval`) in the pipeline to 1 or 2. The preview keeps its full speed.
  Pictures that are not checked give no events, so an object seen very shortly can be missed.
- When the runtime restarts, all its pipelines end and have to be started again.
- When the backend cannot reach the runtime for 15 seconds, it gives up all active pipelines: they show
  `ERROR`, "The video runtime cannot be reached." Runs that are still going are ended when the runtime
  answers again. Start the pipelines again then.

### Check it

```
docker compose --profile gpu --profile demo up --build -d
docker compose exec runtime python3 smoke.py
```

Add the name of another YOLOX model in Triton to check that one, for example `yolox_s_trt`.

This runs two pipelines on the real GPU, beside the backend's own, and checks detections, previews, a
missing camera, a killed process, an unknown model, replacement, stop, and that no password gets into
logs. It needs the model, the clip, and ports 8619 and 8620 free.

What a camera with broken video does is described in [Damaged camera streams](DAMAGED_STREAMS.md).

The unit tests need no GPU:

```
python -m venv runtime/.venv
```

Install the versions listed in `runtime/pyproject.toml` into it, and run `sh runtime/check.sh` with
that environment active.
