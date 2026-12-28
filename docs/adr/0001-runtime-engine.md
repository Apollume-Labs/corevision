# 0001. DeepStream 9.1 with Triton over gRPC as the video runtime

Status: accepted, 2026-12-26

## Context

The spec asks for DeepStream, with inference in Triton. The first target is a Windows 11 PC with an
RTX 3060, Docker Desktop and WSL2. NVIDIA documents DeepStream on WSL2 with limits, and users report
failing hardware decoding there, so it was tried before being chosen.

## Decision

- The runtime image is built on `nvcr.io/nvidia/deepstream:9.1-triton-multiarch`.
- Models run in a separate `nvcr.io/nvidia/tritonserver:25.12-py3` container, reached over gRPC.
- The graph of a pipeline is:

```
per camera: rtspsrc > depay > appsink           (small pipeline of its own)
            appsrc > nvv4l2decoder > leaky queue >
all cameras: nvstreammux > nvinferserver > nvtracker (NvDCF) > metadata to JSON
             > nvmultistreamtiler > nvdsosd > nvv4l2h264enc > RTSP server, /live
```

- There is no parse step for a camera: a damaged stream can crash GStreamer's `h264parse`, and with it
  all cameras of the pipeline.
- The graph is driven from Python (PyGObject). One small C++ library holds the box parser and turns
  DeepStream metadata into JSON.
- A second engine can be added behind the HTTP API of [ADR 0003](0003-process-model-and-runtime-api.md).

## Evidence

Run with a prototype on the PC above, NVIDIA driver 621.47, Docker 29.9.3, kernel 6.18 WSL2:

- NVDEC, `nvstreammux`, `nvinferserver` over gRPC, `nvtracker` with NvDCF and NvSORT, `nvdsosd`, NVENC
  and RTSP out work together, with one and with four 1280x720 H.264 cameras in one pipeline, and with
  four pipelines at once.
- The containers need `NVIDIA_DRIVER_CAPABILITIES=all`. Without it the decoder and encoder libraries
  are not mounted. The extra library mounts in NVIDIA's WSL2 guide were not needed with Docker Desktop.

What does not work, or not by default:

| Finding | Consequence |
|---|---|
| `enable_cuda_buffer_sharing: true`: `Failed to register CUDA shared memory` / `failed to register shared memory region: invalid args` | Frames go to Triton through system memory. Tried between two containers on WSL2 only. |
| `nvurisrcbin` reconnects, but after a short camera outage the whole graph often stopped for good (`v4l2allocator ... failed queueing buffer: Bad file descriptor`) | Each camera is read by its own small pipeline. The decoder stays during an outage and is replaced only when it fails or the codec changes. |
| `nvstreammux` without an explicit `batched-push-timeout` waits forever for a silent camera | It is set to 40000 microseconds. |

Measured speed is not given here: section 4(g) of the DeepStream licence forbids publishing benchmark
results without NVIDIA's written permission (`LicenseAgreementContainer.pdf` in the image).

## Consequences

- **DeepStream is not open source.** It is under the NVIDIA DeepStream licence. CoreVision ships only
  its own MIT files and a Dockerfile; users pull the base image from NVIDIA and build locally. Do not
  push the built image to a registry.
- The licence allows use on NVIDIA GPUs only, and excludes uses where a failure could cause injury or
  death. CoreVision must not be presented as a safety system.
- In the first seconds of a pipeline some frames are dropped while inference warms up.
- With four cameras the delay of the preview differs from run to run. Finding the cause is open work.
- NVIDIA describes DeepStream on WSL2 with limits; native Linux was not tested.
- The base image is large: 9.8 GB to download, 27 GB on disk. Triton adds 7.5 GB and 20.5 GB.
