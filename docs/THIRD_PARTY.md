# Third-party licences

Nightglass itself is [MIT](../LICENSE). It uses the software below, none of which is copied into
this repository. Versions are in `backend/uv.lock`.

## In the backend image

| Licence | Packages |
|---|---|
| MIT | alembic, annotated-doc, annotated-types, anyio, fastapi, h11, Mako, pydantic, pydantic-core, pydantic-settings, python-rapidjson, SQLAlchemy, typing-inspection, urllib3 |
| MIT and PSF-2.0 | greenlet |
| BSD-3-Clause | click, idna, MarkupSafe, protobuf, python-dotenv, starlette, tritonclient, uvicorn |
| BSD-3-Clause, 0BSD, MIT, Zlib, CC0-1.0 | numpy |
| Apache-2.0 | grpcio, ml_dtypes, opentelemetry-api, packaging (or BSD-2-Clause) |
| PSF-2.0 | typing_extensions, Python |
| **LGPL-3.0-only** | psycopg and psycopg-binary, the PostgreSQL driver |

All can be used by an MIT project. psycopg is the only copyleft one. It is used as an
unmodified, separate library that can be replaced, which the LGPL allows; whoever distributes a changed
psycopg must publish those changes.
The image is based on Debian, whose packages have their own licences.

## Services that Compose downloads

Triton is only downloaded when you ask for it with `--profile gpu`.

| Service | Licence |
|---|---|
| PostgreSQL | PostgreSQL License |
| NVIDIA Triton Inference Server | BSD-3-Clause. **Its container image also holds NVIDIA software, such as CUDA, under NVIDIA's own terms, which are not open source.** |

Nightglass does not redistribute these images. The API works without Triton, but models can only be
registered and used with it.

## Models

No model is included. Each has its own licence, and some popular detectors are AGPL-3.0: check
before you use one.
