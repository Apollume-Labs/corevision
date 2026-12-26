# Damaged camera streams

What a camera with broken video does to a pipeline, and how to see it yourself.

## What to expect

- A lightly damaged stream stays online. Pictures that cannot be decoded are missing.
- A heavily damaged one takes that camera offline with the reason `the video cannot be decoded`. The
  other cameras of the pipeline go on. When the video is good again, the camera comes back by itself.
- NVIDIA's decoder can hang on such video, and then cannot be ended. The camera gets a new decoder
  after 5 s. The old one keeps its GPU memory until the pipeline stops, so after three of them the
  camera stays offline with `the video decoder stopped, start the pipeline again`.
- If the video process crashes all the same, only that pipeline becomes `ERROR`, and `last_error` says
  that a damaged stream can be the cause. It is not started again by itself: start it again.

## Reproduce it

It needs the sample clip and the running services, see [Deployment](DEPLOYMENT.md). Start a camera whose
video can be changed. Its image contains FFmpeg, which is GPL software. In the repository folder:

```
docker run -d --rm --name test-camera --network nightglass_default -v ./infra/media/test-camera.yml:/mediamtx.yml:ro -v ./infra/media/clips:/clips:ro bluenviron/mediamtx:1.23.0-ffmpeg
docker exec -d test-camera ffmpeg -v error -re -stream_loop -1 -i /clips/street.mp4 -c copy -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/x
```

Start a pipeline with `rtsp://test-camera:8554/x` and a second camera, `rtsp://demo-camera:8554/cam-1`.
Once both are online, end the good video and send a damaged one:

```
docker exec test-camera pkill ffmpeg
docker exec -d test-camera ffmpeg -v error -re -stream_loop -1 -i /clips/street.mp4 -c copy -bsf:v noise=amount=5 -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/x
```

`noise=amount=5` damages the video heavily, `noise=amount=200` lightly: a smaller number is more
damage. Watch the cameras of the pipeline for half a minute. Then run `pkill` and the command with the
good video again. In the end:

```
docker stop test-camera
```
