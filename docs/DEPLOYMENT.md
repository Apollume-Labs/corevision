# Deployment

## The login

At the first start there is no account. The backend writes a setup code into its log, and the first page of
the dashboard asks for it:

```
docker compose logs backend
```

The code changes at each start until there is an account.

**Password forgotten?** On the computer that runs CoreVision, in its folder:

```
docker compose exec backend python -m app.reset_login
```

This removes the account, logs everybody out and shows a new setup code. Cameras, models, pipelines and API
tokens stay. Add `--tokens` to remove the tokens too, for example when somebody else knew the password.

**Other programs** need an API token: open Account in the dashboard, and send it as
`Authorization: Bearer <token>`. For Prometheus, a token that can only look is enough:

```
scrape_configs:
  - job_name: corevision
    authorization:
      credentials_file: /etc/prometheus/corevision-token
    static_configs:
      - targets: ["127.0.0.1:8000"]
```

After a change in `.env`, run `docker compose up -d` with the profiles you use. `docker compose restart` keeps the
old values.

**From another computer** the login needs HTTPS. Put a proxy that has a certificate in front of port 8000,
and add its host name to `ALLOWED_HOSTS`. When the proxy changes the Host header, add the address of the page to
`ALLOWED_ORIGINS`. The live picture then comes over HLS, in browsers that play it by themselves. For
WebRTC, port 8189 must be reachable too, and `webrtcAdditionalHosts` in `infra/media/mediamtx.yml` must name the
address of this computer. This has not been tried yet.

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

Is `cam-1` offline? Then the clip may be missing: run the `clip` command above first. To make the clip again, delete
`infra/media/clips/street.mp4`. With Docker directly on Linux it can belong to root, and then this needs `sudo`.

| Service | Profile | Published on 127.0.0.1 |
|---|---|---|
| `runtime` | `gpu` | nothing |
| `media` | `gpu` | 8189, the video of WebRTC |
| `triton` | `gpu` | 8001 gRPC, 8002 HTTP |
| `demo-camera` | `demo` | nothing |

The ports of Triton can be changed in `.env`, like those of the dashboard and the database. 8189 cannot.

To watch a pipeline in another player, publish its RTSP address, `rtsp://127.0.0.1:<port>/live`, one port per
pipeline. **It has no login**, so every program on this computer can then watch:

```
docker compose -f docker-compose.yml -f compose.rtsp.yml --profile gpu up -d
```

- The runtime's own API on port 8080 has no login. **Do not publish it.** The backend reaches it inside
  the Compose network.
- Ports 8888 and 8889 of `media` have no login either. **Do not publish them.** The backend passes the
  previews on after it has checked the login.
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
