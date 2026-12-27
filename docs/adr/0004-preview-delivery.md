# 0004. RTSP from the pipeline, WebRTC and HLS through MediaMTX

Status: accepted, 2026-12-26

## Context

The spec promises `rtsp://<host>:<output_rtsp_port>/live` per pipeline. Browsers cannot play RTSP.
Encoding the picture a second time for browsers would waste the GPU.

## Decision

- Each pipeline encodes once (H.264, baseline, no B-frames, a key frame every second) and serves it from
  its own RTSP server at `rtsp://<host>:<output_rtsp_port>/live`.
- One [MediaMTX](https://github.com/bluenviron/mediamtx) 1.23.0 container (MIT) turns that into WebRTC
  and HLS without encoding again. It connects only while somebody is watching.
- One path rule covers all pipelines, so nothing has to be configured when a pipeline starts:

```yaml
paths:
  "~^live/([0-9]{4,5})$":
    source: rtsp://runtime:$G1/live
    sourceOnDemand: yes
    rtspTransport: tcp
```

| Use | Address |
|---|---|
| RTSP player | `rtsp://127.0.0.1:<port>/live` |
| Browser, WebRTC (WHEP), changed by [0006](0006-login.md) | `http://127.0.0.1:8889/live/<port>/whep` |
| Browser, HLS as fallback, changed by [0006](0006-login.md) | `http://127.0.0.1:8888/live/<port>/index.m3u8` |

- The dashboard tries WebRTC first and uses HLS if no picture arrives within 5 s.
- With several cameras the picture is a grid of `n` x `n` tiles, `n = ceil(sqrt(cameras))`: 1x1 for one
  camera, 2x2 for 2 to 4, 3x3 for 5 to 9. It is filled row by row in the order of the start request,
  and tiles without a camera stay empty. So every tile has the shape of the whole picture, and no
  camera is stretched. The dashboard uses this to put "offline" over the tile of a camera whose status
  is offline.
- The picture is 1280x720 unless the pipeline sets another `width` and `height`. The bit rate follows
  the size.
- Changed by [0006](0006-login.md): only the WebRTC video port is published by default.
- `runtime` publishes the output port range on 127.0.0.1. MediaMTX publishes 8888, 8889 and the WebRTC
  media port, also on 127.0.0.1. Its own RTSP port and its API are not published.

## Two settings that matter with Docker

- WebRTC media uses TCP, `webrtcLocalTCPAddress: :8189`, with `webrtcAdditionalHosts: [127.0.0.1]`.
- The media port must have the same number inside and outside the container. MediaMTX tells the browser
  the inside number. With different numbers the connection fails after 10 s with
  `deadline exceeded while waiting connection`.

## Evidence

Tried on the target PC with a prototype and this path rule, on other host ports. RTSP, HLS and WebRTC
were later checked through the finished services too:

- An RTSP client reads `/live` as H.264 Constrained Baseline, 1280x720.
- A Chromium-based browser played a four-camera grid over WebRTC, with boxes, class names, scores and
  track numbers.
- The HLS playlist was served. HLS playback in a browser and Firefox were not tried.

## Consequences

- Watching costs no GPU time beyond the one encoder that runs anyway.
- MediaMTX can reach any port of the `runtime` container that matches the rule, but no other host.
- Keep the output port range small, for example 20 ports: Docker opens every published port at start.
- The image variant with FFmpeg contains GPL software. Only the test camera needs it, not the product.
