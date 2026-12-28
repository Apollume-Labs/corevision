"""A stand-in for the backend and MediaMTX, to work on the dashboard without Docker or a GPU.

    python -m tests.dashboard.mock_server [--port 8700] [--clips FOLDER] [--empty]

It keeps everything in memory and checks requests and answers with the real schemas. Nothing is
detected: the objects are made up. Change what it does while it runs with POST /_mock and any of
    {"api": false, "database": false, "triton": false, "runtime": false}   parts that are down
    {"camera": 2, "online": false, "reason": "no video received"}   ("reason" can be left out)
    {"drop_events": true}   {"frozen": true}
    {"login": "logged_in"}   or login_required, setup_required. Any password but "wrong" is right
For a moving preview, keep /publisher.html of the second port open in another tab. It plays
one.mp4 or four.mp4 from the clips folder. /_repo/tests/dashboard/run.html runs the unit tests.
"""

import argparse
import base64
import contextlib
import hashlib
import json
import logging
import mimetypes
import random
import re
import struct
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ValidationError

from app.api.dashboard import _POLICY, FILES
from app.api.v1.login import (
    LogIn,
    NewToken,
    PasswordChange,
    SessionResponse,
    Setup,
    TokenCreate,
    TokenResponse,
)
from app.core.camera_url import keep_stored_password, mask_url
from app.core.errors import (
    Conflict,
    CoreVisionError,
    Forbidden,
    Invalid,
    NotFound,
    Unauthorized,
    Unavailable,
)
from app.schemas.camera import CameraCreate, CameraResponse, CameraUpdate
from app.schemas.model import ModelCheck, ModelCheckResult, ModelCreate, ModelResponse
from app.schemas.pipeline import (
    PipelineCreate,
    PipelineDisplay,
    PipelineMetrics,
    PipelineResponse,
    PipelineUpdate,
)
from app.schemas.runtime import Detection, DetectionEvent

log = logging.getLogger("mock")
BACKEND = Path(__file__).parents[2]
ACTIVE = {"STARTING", "RUNNING", "STOPPING"}
TRITON_MODELS = ["yolox_s", "yolox_s_trt"]
Row = dict[str, Any]


def now() -> datetime:
    return datetime.now(UTC)


class World:
    """The state of everything."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.up = {"api": True, "database": True, "triton": True, "runtime": True}
        self.frozen = False
        self.login = "logged_in"
        self.tokens: dict[int, Row] = {}
        self.sockets_since = 0.0  # older event connections are cut
        self.cameras: dict[int, Row] = {}
        self.models: dict[int, Row] = {}
        self.pipelines: dict[int, Row] = {}
        self.unreachable: set[int] = set()
        self.ids = 0
        self.offers: dict[int, Row] = {}

    def next_id(self) -> int:
        self.ids += 1
        return self.ids

    def fill(self) -> None:
        for name, host, tags in (
            ("Entrance", "192.168.1.20", "ground floor"),
            ("Courtyard", "192.168.1.21", "outside"),
            ("Workshop", "192.168.1.22", "ground floor, tools"),
            ("Corridor", "192.168.1.23", None),
        ):
            url = f"rtsp://viewer:example@{host}:554/stream1"
            self.add_camera(CameraCreate(name=name, rtsp_url=url, tags=tags))
        self.add_model(ModelCreate(name="YOLOX-S", triton_model_name="yolox_s"))
        for name, cameras in (("All cameras", [1, 2, 3, 4]), ("Entrance only", [1])):
            self.add_pipeline(PipelineCreate(name=name, camera_ids=cameras, model_id=5))
        self.add_token(TokenCreate(name="Prometheus", scope="read"))

    # The login

    def account(self, method: str, path: str, body: bytes) -> tuple[int, Any]:
        if (method, path) == ("GET", "session"):
            name = "Admin" if self.login == "logged_in" else None
            return 200, SessionResponse(state=self.login, name=name).model_dump()  # type: ignore[arg-type]
        if (method, path) == ("POST", "setup"):
            if Setup.model_validate_json(body).code == "wrong":
                raise Forbidden("wrong_setup_code", "This is not the newest setup code.")
            self.login = "logged_in"
        elif (method, path) == ("POST", "session"):
            self.check_password(LogIn.model_validate_json(body).password.get_secret_value())
            self.login = "logged_in"
        elif self.login != "logged_in":
            raise Unauthorized(self.login, "Log in first.")
        elif (method, path) == ("DELETE", "session"):
            self.login = "login_required"
        elif path == "account/password":
            data = PasswordChange.model_validate_json(body)
            self.check_password(data.old_password.get_secret_value())
        elif (method, path) == ("GET", "tokens"):
            return 200, [out(TokenResponse, token) for token in self.tokens.values()]
        elif (method, path) == ("POST", "tokens"):
            return 201, out(NewToken, self.add_token(TokenCreate.model_validate_json(body)))
        else:
            del self.tokens[int(path.split("/")[1])]
        return 204, None

    def check_password(self, password: str) -> None:
        if password == "wrong":
            raise Unauthorized("wrong_login", "The name or the password is not right.")

    def add_token(self, data: TokenCreate) -> Row:
        ends = now() + timedelta(days=data.days) if data.days else None
        token = {"id": self.next_id(), "created_at": now(), "expires_at": ends}
        token |= {"last_used_at": None, "token": "cv_example", **data.model_dump()}
        self.tokens[token["id"]] = token
        return token

    # Cameras

    def probe(self, camera: Row) -> None:
        offline = camera["id"] in self.unreachable or "offline" in camera["rtsp_url"]
        camera["status"] = "offline" if offline else "online"
        camera["status_reason"] = "The camera did not answer within 5 seconds." if offline else None
        camera["checked_at"] = now()

    def add_camera(self, data: CameraCreate) -> Row:
        if "***" in data.rtsp_url:
            raise masked()
        self.unique(self.cameras, data.name, "camera")
        camera = {"id": self.next_id(), "created_at": now(), "updated_at": None}
        camera |= data.model_dump()
        self.probe(camera)
        self.cameras[camera["id"]] = camera
        return camera

    def change_camera(self, camera: Row, data: CameraUpdate) -> Row:
        changes = data.model_dump(exclude_unset=True)
        if "rtsp_url" in changes:
            try:
                changes["rtsp_url"] = keep_stored_password(changes["rtsp_url"], camera["rtsp_url"])
            except ValueError:
                raise masked() from None
        moved = changes.get("rtsp_url", camera["rtsp_url"]) != camera["rtsp_url"]
        if moved or changes.get("enabled", camera["enabled"]) != camera["enabled"]:
            self.refuse_in_use("camera", camera)
        if "name" in changes:
            self.unique(self.cameras, changes["name"], "camera", camera)
        camera.update(changes, updated_at=now())
        if moved:
            self.probe(camera)
        return camera

    def delete_camera(self, camera: Row) -> None:
        self.refuse_in_use("camera", camera)
        del self.cameras[camera["id"]]
        for pipeline in self.pipelines.values():
            if camera["id"] in pipeline["camera_ids"]:
                pipeline["camera_ids"].remove(camera["id"])
                pipeline["missing"].append(f"camera '{camera['name']}'")

    # Models

    def add_model(self, data: ModelCreate) -> Row:
        self.need_triton()
        name, version = data.triton_model_name, data.triton_model_version
        if name not in TRITON_MODELS or version != "1":
            raise NotFound(
                "triton_model_not_found", f"Triton has no model '{name}' with version {version}."
            )
        self.unique(self.models, data.name, "model")
        model = {"id": self.next_id(), "created_at": now(), "updated_at": None}
        model |= data.model_dump()
        self.models[model["id"]] = model
        return self.with_status(model)

    def check_model(self, data: ModelCheck) -> ModelCheckResult:
        """Every model here has the 80 classes of COCO, and no other labels file is there."""
        found = data.triton_model_name in TRITON_MODELS and data.triton_model_version == "1"
        names = self.with_status({"labels_file": data.labels_file})["classes"]
        return ModelCheckResult(
            status="available" if found else "missing",
            model_classes=80 if found else None,
            classes=names,
            matches=len(names) == 80 if found and names else None,
        )

    def with_status(self, model: Row) -> Row:
        names = None
        if self.up["runtime"] and model["labels_file"] is None:
            names = (BACKEND.parent / "runtime/labels/coco80.txt").read_text("utf-8").splitlines()
        status = "available" if self.up["triton"] else "error"
        return {**model, "status": status, "classes": names}

    def need_triton(self) -> None:
        if not self.up["triton"]:
            time.sleep(3)
            raise Unavailable("triton_unavailable", "Triton does not answer.")

    def delete_model(self, model: Row) -> None:
        self.refuse_in_use("model", model)
        del self.models[model["id"]]
        for pipeline in self.pipelines.values():
            if pipeline["model_id"] == model["id"]:
                pipeline["model_id"] = None
                pipeline["missing"].append(f"model '{model['name']}'")

    # Pipelines

    def add_pipeline(self, data: PipelineCreate) -> Row:
        self.unique(self.pipelines, data.name, "pipeline")
        pipeline: Row = {
            "id": self.next_id(),
            "created_at": now(),
            "updated_at": None,
            "state": "CREATED",
            "last_error": None,
            "started_at": None,
            "stopped_at": None,
            "missing": [],
            "run": 0,
        }
        self.apply(pipeline, data.model_dump())
        self.pipelines[pipeline["id"]] = pipeline
        return pipeline

    def change_pipeline(self, pipeline: Row, data: PipelineUpdate) -> Row:
        self.refuse_active(pipeline)
        changes = data.model_dump(exclude_unset=True)
        if "name" in changes:
            self.unique(self.pipelines, changes["name"], "pipeline", pipeline)
        self.apply(pipeline, changes)
        pipeline["updated_at"] = now()
        return pipeline

    def apply(self, pipeline: Row, values: Row) -> None:
        if "model_id" in values:
            self.find(self.models, values["model_id"], "model")
            pipeline["missing"] = [m for m in pipeline["missing"] if m.startswith("camera")]
        if "camera_ids" in values:
            for camera_id in values["camera_ids"]:
                self.find(self.cameras, camera_id, "camera")
            pipeline["missing"] = [m for m in pipeline["missing"] if m.startswith("model")]
        if "output_rtsp_port" in values:
            owners = {
                p["output_rtsp_port"]: p["name"]
                for p in self.pipelines.values()
                if p["id"] != pipeline["id"]
            }
            wanted = values["output_rtsp_port"]
            if wanted in owners:
                raise Conflict(
                    "port_taken", f"Port {wanted} belongs to pipeline '{owners[wanted]}'."
                )
            free = (port for port in range(8601, 8621) if port not in owners)
            values["output_rtsp_port"] = wanted or next(free)
        pipeline.update(values)

    def delete_pipeline(self, pipeline: Row) -> None:
        self.refuse_active(pipeline)
        del self.pipelines[pipeline["id"]]

    def start(self, pipeline: Row) -> Row:
        with self.lock:
            name = pipeline["name"]
            if pipeline["state"] in ACTIVE:
                raise wrong_state(pipeline, "started")
            if pipeline["missing"]:
                missing = ", ".join(pipeline["missing"])
                raise Conflict(
                    "pipeline_incomplete",
                    f"Pipeline '{name}' cannot start. Missing: {missing}.",
                    missing=pipeline["missing"],
                )
            cameras = [self.cameras[c] for c in pipeline["camera_ids"]]
            if disabled := [c for c in cameras if not c["enabled"]]:
                names = ", ".join(f"'{c['name']}'" for c in disabled)
                raise Conflict(
                    "camera_disabled",
                    f"Pipeline '{name}' cannot start. Disabled cameras: {names}.",
                    cameras=[{"id": c["id"], "name": c["name"]} for c in disabled],
                )
            pipeline.update(
                state="STARTING", last_error=None, started_at=None, run=pipeline["run"] + 1
            )
            if not self.up["runtime"]:
                message = "The video runtime cannot be reached."
                self.fail(pipeline, message)
                raise Unavailable("runtime_unavailable", message)
            threading.Timer(3, self.come_up, (pipeline, pipeline["run"])).start()
            return dict(pipeline)

    def come_up(self, pipeline: Row, run: int) -> None:
        with self.lock:
            if pipeline["run"] != run or pipeline["state"] != "STARTING":
                return
            cameras = [self.cameras[c] for c in pipeline["camera_ids"]]
            if not self.up["triton"]:
                self.fail(pipeline, "Triton could not run the model 'yolox_s'.")
            elif all(c["status"] == "offline" for c in cameras):
                reasons = ", ".join(f"camera {c['id']}: cannot connect" for c in cameras)
                self.fail(pipeline, f"No video within 30 s ({reasons}).")
            else:
                pipeline.update(
                    state="RUNNING", started_at=now(), shown_from=pipeline["threshold"], follow=None
                )

    def fail(self, pipeline: Row, message: str) -> None:
        pipeline.update(state="ERROR", last_error=message, stopped_at=now())

    def stop(self, pipeline: Row) -> Row:
        with self.lock:
            if pipeline["state"] not in ("STARTING", "RUNNING"):
                raise wrong_state(pipeline, "stopped")
            pipeline["state"] = "STOPPING"
        time.sleep(1.5)
        pipeline.update(state="STOPPED", stopped_at=now())
        return pipeline

    def restart(self, pipeline: Row) -> Row:
        if pipeline["state"] in ("STARTING", "RUNNING"):
            self.stop(pipeline)
        return self.start(pipeline)

    def metrics(self, pipeline: Row) -> PipelineMetrics:
        if pipeline["state"] != "RUNNING":
            return PipelineMetrics(last_error=pipeline["last_error"])
        cameras = [self.cameras[c] for c in pipeline["camera_ids"]]
        return PipelineMetrics(
            fps_per_camera={
                c["id"]: 0 if c["status"] == "offline" else random.uniform(24.7, 25.2)
                for c in cameras
            },
            avg_inference_latency_ms=random.uniform(20, 26),
            frames_dropped=3,
            pipeline_uptime_seconds=(now() - pipeline["started_at"]).total_seconds(),
            display_min_score=pipeline["shown_from"],
            display_follow=pipeline["follow"],
            last_error=None,
        )

    def set_display(self, pipeline: Row, wanted: PipelineDisplay) -> PipelineDisplay:
        """The clips are recordings, so their marks stay as they are."""
        if pipeline["state"] != "RUNNING":
            raise wrong_state(pipeline, "displayed differently")
        changes = wanted.model_dump(exclude_unset=True)
        if changes.get("min_score", 1) < pipeline["threshold"]:
            raise Invalid("below_threshold", "min_score is below the threshold of the pipeline.")
        pipeline["shown_from"] = changes.get("min_score", pipeline["shown_from"])
        pipeline["follow"] = changes.get("follow", pipeline["follow"])
        return PipelineDisplay(min_score=pipeline["shown_from"], follow=pipeline["follow"])

    def events(self, pipeline: Row) -> list[DetectionEvent]:
        """One made-up frame of each camera that is online."""
        if pipeline["state"] != "RUNNING":
            return []
        t = time.time()
        events = []
        for camera_id in pipeline["camera_ids"]:
            if self.cameras[camera_id]["status"] == "offline":
                continue
            detections = []
            # Each object is there for 9 of every 12 seconds, then the next one comes.
            for slot, name in enumerate(("person", "dog", "bicycle")):
                phase = t / 12 + slot / 3 + camera_id / 7
                if phase % 1 < 0.75:
                    x = 100 + phase % 1 * 900
                    detections.append(
                        Detection(
                            xyxy=(x, 200, x + 80, 420),
                            score=round(0.55 + 0.4 * (phase % 1), 2),
                            class_name=name,
                            track_id=int(phase) % 1000 * 3 + slot
                            if pipeline["tracker_enabled"]
                            else None,
                        )
                    )
            events.append(
                DetectionEvent(
                    pipeline_id=pipeline["id"],
                    camera_id=camera_id,
                    ts=t,
                    frame_id=int(t * 25) % 100000,
                    frame_width=1280,
                    frame_height=720,
                    detections=detections,
                )
            )
        return events

    # Rules

    def find(self, table: dict[int, Row], row_id: int, kind: str) -> Row:
        if row_id not in table:
            raise NotFound(f"{kind}_not_found", f"{kind.capitalize()} {row_id} does not exist.")
        return table[row_id]

    def unique(self, table: dict[int, Row], name: str, kind: str, me: Row | None = None) -> None:
        if any(row["name"] == name and row is not me for row in table.values()):
            raise Conflict("name_taken", f"A {kind} named '{name}' already exists.")

    def refuse_active(self, pipeline: Row) -> None:
        if pipeline["state"] in ACTIVE:
            raise Conflict(
                "pipeline_active",
                f"Pipeline '{pipeline['name']}' is {pipeline['state']}. Stop it first.",
                state=pipeline["state"],
            )

    def refuse_in_use(self, kind: str, row: Row) -> None:
        users = [
            p
            for p in self.pipelines.values()
            if p["state"] in ACTIVE
            and (row["id"] in p["camera_ids"] if kind == "camera" else p["model_id"] == row["id"])
        ]
        if users:
            names = ", ".join(f"'{p['name']}'" for p in users)
            raise Conflict(
                f"{kind}_in_use",
                f"The {kind} '{row['name']}' is in use. Stop these pipelines first: {names}.",
                pipelines=[{"id": p["id"], "name": p["name"]} for p in users],
            )


def masked() -> Invalid:
    return Invalid("masked_password", "The password in rtsp_url is masked.")


def wrong_state(pipeline: Row, verb: str) -> Conflict:
    return Conflict(
        "invalid_state",
        f"Pipeline '{pipeline['name']}' is {pipeline['state']} and cannot be {verb} now.",
        state=pipeline["state"],
    )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    world: World
    clips: Path | None

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format, *args)

    def send(
        self, status: int, body: bytes = b"", kind: str = "application/json", **headers: str
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, value: Any, status: int = 200) -> None:
        self.send(status, json.dumps(value).encode())

    def body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def send_file(self, path: Path, **headers: str) -> None:
        if not path.is_file():
            self.send(404)
            return
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".js":
            kind = "text/javascript"
        data = path.read_bytes()
        part = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        if part:
            first, last = int(part[1]), int(part[2] or len(data) - 1)
            headers["Content-Range"] = f"bytes {first}-{last}/{len(data)}"
            self.send(206, data[first : last + 1], kind, **headers)
        else:
            self.send(200, data, kind, Accept_Ranges="bytes", **headers)


class Api(Handler):
    def do_GET(self) -> None:
        self.answer()

    do_POST = do_PUT = do_PATCH = do_DELETE = do_GET

    def answer(self) -> None:
        path = urlsplit(self.path).path
        body = self.body()
        if path == "/_mock":
            self.control(json.loads(body))
        elif path.startswith(("/_repo/app/dashboard/", "/_repo/tests/dashboard/")):
            file = (BACKEND / path.removeprefix("/_repo/")).resolve()
            self.send_file(file) if file.is_relative_to(BACKEND) else self.send(404)
        elif not self.world.up["api"] and path.startswith(("/api/", "/health", "/ws/")):
            self.send(502, b"Bad gateway", "text/plain")
        elif path.startswith("/ws/"):
            self.serve_events(path)
        elif path.startswith("/preview/"):
            self.preview(path, body)
        elif path.startswith(("/api/", "/health")):
            self.call(path, body)
        else:
            file = (FILES / (path.lstrip("/") or "index.html")).resolve()
            policy = {"Content_Security_Policy": _POLICY, "Cache_Control": "no-cache"}
            self.send_file(file, **policy) if file.is_relative_to(FILES) else self.send(404)

    def preview(self, path: str, body: bytes) -> None:
        """WHEP as the backend does it. The publisher page plays the part of the pipeline."""
        world = self.world
        found = re.fullmatch(r"/preview/(\d+)/whep(/\d+)?", path)
        if found and self.command == "DELETE":
            self.send(204)
            return
        pipeline = world.pipelines.get(int(found[1])) if found else None
        if self.command != "POST" or pipeline is None or not live(pipeline):
            self.send(404)
            return
        with world.lock:
            offer_id = world.next_id()
            clip = "one.mp4" if len(pipeline["camera_ids"]) == 1 else "four.mp4"
            offer = {"port": pipeline["output_rtsp_port"], "sdp": body.decode(), "clip": clip}
            world.offers[offer_id] = offer
        for _ in range(80):
            if "answer" in offer:
                place = f"{path}/{offer_id}"
                self.send(201, offer["answer"].encode(), "application/sdp", Location=place)
                return
            time.sleep(0.05)
        del world.offers[offer_id]
        self.send(404)

    def control(self, wanted: Row) -> None:
        world = self.world
        with world.lock:
            world.up.update({k: v for k, v in wanted.items() if k in world.up})
            world.frozen = wanted.get("frozen", world.frozen)
            world.login = wanted.get("login", world.login)
            if wanted.get("drop_events"):
                world.sockets_since = time.time()
            if "camera" in wanted:
                camera = world.cameras[wanted["camera"]]
                (world.unreachable.discard if wanted["online"] else world.unreachable.add)(
                    camera["id"]
                )
                world.probe(camera)
                if not wanted["online"] and "reason" in wanted:
                    camera["status_reason"] = wanted["reason"]
        self.send(204)

    def call(self, path: str, body: bytes) -> None:
        try:
            status, value = self.route(path, body)
        except CoreVisionError as error:
            self.fail(error.status, error.code, error.message, error.details)
        except ValidationError as error:
            fields = [
                {
                    "field": ".".join(map(str, e["loc"])),
                    "message": e["msg"].removeprefix("Value error, "),
                }
                for e in error.errors()
            ]
            names = ", ".join(dict.fromkeys(f["field"] for f in fields))
            message = f"The request is not valid: {names}."
            self.fail(422, "validation_error", message, {"fields": fields})
        else:
            if status == 204:
                self.send(204)
            else:
                self.send_json(value, status)

    def fail(self, status: int, code: str, message: str, details: Row) -> None:
        error = {"code": code, "message": message, "details": details}
        self.send_json({"error": error, "request_id": "mock"}, status)

    def route(self, path: str, body: bytes) -> tuple[int, Any]:
        world, method = self.world, self.command
        if path == "/health":
            return 200, {"status": "healthy", "service": "mock"}
        account = path.removeprefix("/api/v1/")
        if world.login != "logged_in" or account.startswith(
            ("session", "setup", "account", "tokens")
        ):
            return world.account(method, account, body)
        if path == "/api/v1/extensions":
            return 200, []
        if not world.up["database"]:
            raise Unavailable(
                "database_unavailable", "The database is not available. Try again in a moment."
            )
        if path == "/health/ready":
            if not world.up["triton"]:
                time.sleep(3)
            states = {k: "available" if v else "unavailable" for k, v in world.up.items()}
            return 200, {
                "status": "ready",
                "version": "0.1.0",
                **{k: v for k, v in states.items() if k != "api"},
            }

        parts = path.removeprefix("/api/v1/").split("/")
        if path == "/api/v1/models/triton":
            world.need_triton()
            return 200, TRITON_MODELS
        if path == "/api/v1/models/check":
            world.need_triton()
            return 200, world.check_model(ModelCheck.model_validate_json(body)).model_dump()
        table, shape, create, change = {
            "cameras": (world.cameras, camera_out, world.add_camera, world.change_camera),
            "models": (world.models, model_out, world.add_model, None),
            "pipelines": (world.pipelines, pipeline_out, world.add_pipeline, world.change_pipeline),
        }[parts[0]]
        kind = parts[0].removesuffix("s")
        if len(parts) == 1:
            if method == "POST":
                schema = {"cameras": CameraCreate, "models": ModelCreate}.get(
                    parts[0], PipelineCreate
                )
                if parts[0] == "cameras":
                    time.sleep(1)  # the connection check
                return 201, shape(create(schema.model_validate_json(body)))
            offset = int(parse_qs(urlsplit(self.path).query).get("offset", ["0"])[0])
            if parts[0] == "models":
                if not world.up["triton"] and table:
                    time.sleep(3)
                return 200, [shape(world.with_status(row)) for row in list(table.values())[offset:]]
            return 200, [shape(row) for row in list(table.values())[offset:]]
        row = world.find(table, int(parts[1]), kind)
        if parts[2:] == ["display"]:
            data = PipelineDisplay.model_validate_json(body)
            return 200, world.set_display(row, data).model_dump()
        if len(parts) > 2:
            return 200, self.action(parts[0], "/".join(parts[2:]), row)
        if method == "DELETE":
            getattr(world, f"delete_{kind}")(row)
            return 204, None
        if method == "PATCH" and change:
            schema = CameraUpdate if kind == "camera" else PipelineUpdate
            return 200, shape(change(row, schema.model_validate_json(body)))
        return 200, shape(world.with_status(row) if kind == "model" else row)

    def action(self, table: str, name: str, row: Row) -> Any:
        world = self.world
        if table == "cameras" and name == "check":
            time.sleep(1)
            world.probe(row)
            return camera_out(row)
        if name == "metrics":
            return world.metrics(row).model_dump(mode="json")
        if name == "detections/latest":
            return [event.model_dump(mode="json") for event in world.events(row)]
        action: Callable[[Row], Row] = {
            "start": world.start,
            "stop": world.stop,
            "restart": world.restart,
        }[name]
        return pipeline_out(action(row))

    # The part of RFC 6455 that sending text needs.
    def serve_events(self, path: str) -> None:
        key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        accept = base64.b64encode(hashlib.sha1(key.encode()).digest()).decode()
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        pipeline_id = int(path.split("/")[3])
        opened, run = time.time(), None
        try:
            while self.world.up["api"] and opened > self.world.sockets_since:
                pipeline = self.world.pipelines.get(pipeline_id)
                if pipeline is None:
                    reason = f"Pipeline {pipeline_id} does not exist.".encode()
                    self.frame(8, struct.pack("!H", 4404) + reason)
                    return
                run = pipeline["run"] if run is None else run
                if pipeline["run"] != run:
                    self.frame(8, struct.pack("!H", 4001) + b"new run")
                    return
                for event in self.world.events(pipeline):
                    self.frame(1, event.model_dump_json().encode())
                # Frames that infer_interval skips send no event.
                pause = max(0.1, (pipeline["infer_interval"] + 1) / 25)
                due = time.time() + pause
                while time.time() < due and pipeline["run"] == run and self.world.up["api"]:
                    time.sleep(0.1)
        except OSError:
            pass  # the page was closed

    def frame(self, opcode: int, data: bytes) -> None:
        size = bytes([len(data)]) if len(data) < 126 else struct.pack("!BH", 126, len(data))
        self.wfile.write(bytes([0x80 | opcode]) + size + data)


class Media(Handler):
    """For the publisher page, which sends the video of the pipelines."""

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        world = self.world
        if path == "/publisher.html":
            self.send_file(Path(__file__).with_name("publisher.html"))
        elif path == "/publisher.js":
            self.send_file(Path(__file__).with_name("publisher.js"))
        elif path == "/offers":
            with world.lock:
                offers = [
                    {"id": i, "port": o["port"], "clip": o["clip"], "sdp": o["sdp"]}
                    for i, o in world.offers.items()
                    if not o.get("taken")
                ]
                for offer in offers:
                    world.offers[offer["id"]]["taken"] = True
                running = [p["output_rtsp_port"] for p in world.pipelines.values() if live(p)]
            self.send_json({"offers": offers, "running": running, "frozen": world.frozen})
        elif self.clips and path in ("/one.mp4", "/four.mp4"):
            self.send_file(self.clips / path[1:])
        else:
            self.send(404)

    def do_POST(self) -> None:
        body, world = self.body().decode(), self.world
        path = urlsplit(self.path).path
        if path.startswith("/answers/"):
            world.offers[int(path.split("/")[2])]["answer"] = body
            self.send(204)
            return
        self.send(404)


def live(pipeline: Row) -> bool:
    return pipeline["state"] == "RUNNING"


def out(schema: type[BaseModel], row: Row) -> Any:
    return schema.model_validate(row, from_attributes=False).model_dump(mode="json")


def camera_out(row: Row) -> Any:
    shown = out(CameraResponse, row)
    assert shown["rtsp_url"] == mask_url(row["rtsp_url"])
    return shown


def model_out(row: Row) -> Any:
    return out(ModelResponse, row)


def pipeline_out(row: Row) -> Any:
    return out(PipelineResponse, row)


def serve(
    port: int, *, clips: Path | None = None, empty: bool = False
) -> list[ThreadingHTTPServer]:
    """Both servers, not yet running. Port 0 takes free ones."""
    world = World()
    if not empty:
        world.fill()
    media = ThreadingHTTPServer(("127.0.0.1", port and port + 1), Media)
    api = ThreadingHTTPServer(("127.0.0.1", port), Api)
    Handler.world, Handler.clips = world, clips
    return [api, media]


def main() -> None:
    parser = argparse.ArgumentParser(description="Stand-in for the backend and MediaMTX")
    parser.add_argument("--port", type=int, default=8700, help="the media port is one higher")
    parser.add_argument("--clips", type=Path, help="folder with one.mp4 and four.mp4")
    parser.add_argument("--empty", action="store_true", help="start without cameras")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    servers = serve(args.port, clips=args.clips, empty=args.empty)
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("Dashboard: http://127.0.0.1:%d/", args.port)
    log.info("Preview source: http://127.0.0.1:%d/publisher.html", args.port + 1)
    with contextlib.suppress(KeyboardInterrupt):
        threading.Event().wait()


if __name__ == "__main__":
    main()
