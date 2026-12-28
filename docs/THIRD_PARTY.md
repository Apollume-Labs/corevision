# Third-party licences

Nightglass itself is [MIT](../LICENSE). It uses the software below. Only the dashboard's font
is copied into this repository. Versions of the Python packages are in `backend/uv.lock`.

## In this repository

| Part | Licence |
|---|---|
| Hanken Grotesk, in `backend/app/dashboard/fonts` (subset, converted to WOFF2) | SIL Open Font License 1.1, © 2021 The Hanken Grotesk Project Authors, text in `OFL.txt` beside it |
| Unbounded, in `backend/app/dashboard/fonts` (subset, WOFF2) | SIL Open Font License 1.1, © 2022 The Unbounded Project Authors, text in `OFL.txt` beside it |

## In the backend image

| Licence | Packages |
|---|---|
| MIT | alembic, annotated-doc, annotated-types, anyio, fastapi, h11, Mako, pydantic, pydantic-core, pydantic-settings, python-rapidjson, SQLAlchemy, typing-inspection, urllib3 |
| MIT and PSF-2.0 | greenlet |
| BSD-3-Clause | click, httpcore, httpx, idna, MarkupSafe, protobuf, python-dotenv, starlette, tritonclient, uvicorn, websockets |
| BSD-3-Clause, 0BSD, MIT, Zlib, CC0-1.0 | numpy |
| Apache-2.0 | grpcio, ml_dtypes, opentelemetry-api, packaging (or BSD-2-Clause) |
| Apache-2.0 and BSD-2-Clause | prometheus-client |
| MPL-2.0 | certifi, the list of certificate authorities |
| PSF-2.0 | typing_extensions, Python |
| **LGPL-3.0-only** | psycopg and psycopg-binary, the PostgreSQL driver |

All can be used by an MIT project. psycopg and certifi are copyleft. certifi asks that
changes to its own files be published. psycopg is used as an
unmodified, separate library that can be replaced, which the LGPL allows; whoever distributes a changed
psycopg must publish those changes.
The image is based on Debian, whose packages have their own licences.

## Services that Compose downloads

PostgreSQL is always used. `demo-camera` comes with `--profile demo`, the others with `--profile gpu`.

| Service | Licence |
|---|---|
| PostgreSQL | PostgreSQL License |
| NVIDIA Triton Inference Server | BSD-3-Clause. **Its container image also holds NVIDIA software, such as CUDA, under NVIDIA's own terms, which are not open source.** |
| NVIDIA DeepStream 9.1, the base of the `runtime` image | **NVIDIA's own licence, not open source. NVIDIA GPUs only. Not for uses where a failure could cause injury or death. Speed figures may not be published (section 4(g) of `LicenseAgreementContainer.pdf` in the image).** The image also holds GStreamer (LGPL-2.1-or-later), FastAPI and pydantic (MIT), and Ubuntu packages |
| uvicorn, click, h11, PyGObject, added to the `runtime` image | BSD-3-Clause, BSD-3-Clause, MIT, LGPL-2.1-or-later |
| GStreamer bindings `gir1.2-gstreamer-1.0` and `gir1.2-gst-rtsp-server-1.0`, added to the `runtime` image | LGPL-2.1-or-later |
| glib-networking, added to the `runtime` image for `rtsps://` cameras | LGPL-2.1-or-later |
| MediaMTX, service `media` | MIT |
| MediaMTX with FFmpeg, service `demo-camera` and the clip script | MIT, and **GPL for its FFmpeg**. Only for the demo, not needed by the product |

Nightglass does not redistribute these images. The `runtime` image is built on your computer and
contains NVIDIA software: do not push it to a registry. The API works without the `gpu` profile, but
models can only be registered and pipelines only started with it.

On Windows, the optional `media` test packages of `runtime/pyproject.toml` (GStreamer) include GPL and
proprietary parts. They are not shipped.

## Models

No model is included. Each has its own licence, and some popular detectors are AGPL-3.0: check
before you use one.

`scripts/prepare_model.py` downloads **YOLOX-S** by Megvii Inc., Apache-2.0, from the
[YOLOX releases](https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0) and changes the
file: free batch size, unused values removed. The weights have no licence of their own and are treated
as Apache-2.0. They were trained on COCO, whose images have their own terms. The script uses onnx
(Apache-2.0), onnxruntime (MIT) and numpy (BSD-3-Clause) in a container.

`runtime/labels/coco80.txt` holds the 80 class names of COCO.

## Sample clip

No video is included. `scripts/prepare_clip.sh` downloads
["Traffic on Slovenska street"](https://commons.wikimedia.org/wiki/File:Traffic_on_Slovenska_street.webm)
by Sounds of Changes, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Changes: resized to
1280x720, 25 frames per second, sound removed. Credit the author when you show it.
