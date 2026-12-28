"""What the worker counts and reports. No GStreamer here, so it can be tested anywhere."""

import math
import threading
from collections import deque

OFFLINE_AFTER = 5.0  # seconds without a frame
WINDOW = 10  # seconds that rates and latencies are averaged over
INFERENCE_TIMEOUT = 15  # seconds
FIRST_INFERENCE_TIMEOUT = 25
LATE_AFTER = 1.0  # seconds without progress in inference
MIN_STEP = 2_000_000  # ns between the timestamps of two frames of one camera


class CameraStats:
    """Follows the frames of one camera by their timestamps."""

    def __init__(self, camera_id: int) -> None:
        self.camera_id = camera_id
        self.done = 0  # frames that came out of inference
        self.dropped = 0  # frames received from the camera that never did
        self.last = -math.inf  # when the last one came out
        self._on_the_way: deque[int] = deque(maxlen=1000)
        self._history: deque[tuple[float, int]] = deque(maxlen=WINDOW + 1)

    def sent(self, pts: int) -> None:
        self._on_the_way.append(pts)

    def skipped(self) -> None:
        self.dropped += 1

    def came_out(self, pts: int, now: float) -> None:
        """Frames of one camera leave in order: whatever is older was dropped on the way."""
        waiting = self._on_the_way
        while waiting and waiting[0] < pts - MIN_STEP // 2:
            waiting.popleft()
            self.dropped += 1
        if waiting and waiting[0] <= pts + MIN_STEP // 2:
            waiting.popleft()
        self.done += 1
        self.last = now

    def report(self, now: float, reason: str | None) -> dict[str, object]:
        """Called once a second."""
        self._history.append((now, self.done))
        since, before = self._history[0]
        online = now - self.last < OFFLINE_AFTER
        fps = (self.done - before) / (now - since) if online and now > since else 0.0
        return {
            "camera_id": self.camera_id,
            "online": online,
            "reason": None if online else reason,
            "fps": round(fps, 2),
            "frames_dropped": self.dropped,
        }


class InferenceTimer:
    """How long batches stay in nvinferserver, and whether they still come out.

    Batches go in and come out in different threads, and a third one reads the result.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._inside: dict[int, float] = {}
        self._times: deque[tuple[float, float]] = deque(maxlen=10_000)
        self._waiting_since: float | None = None
        self._finished = False

    def enter(self, pts: int, now: float) -> None:
        with self._lock:
            if self._waiting_since is None:
                self._waiting_since = now
            if len(self._inside) > 1000:
                self._inside.clear()
            self._inside[pts] = now

    def leave(self, pts: int, now: float, inferred: bool) -> None:
        """`inferred` is false for a batch that `infer_interval` lets pass without a request."""
        with self._lock:
            entered = self._inside.pop(pts, None)
            if entered is not None and inferred:
                self._times.append((now, (now - entered) * 1000))
            self._waiting_since = now if self._inside else None
            self._finished = True

    def average_ms(self, now: float) -> float | None:
        with self._lock:
            times = [ms for when, ms in self._times if when > now - WINDOW]
        return round(sum(times) / len(times), 2) if times else None

    def is_stuck(self, now: float) -> bool:
        """Whether inference has had work for too long without finishing any."""
        with self._lock:
            # The first request can take longer, as Triton prepares the model for it.
            limit = INFERENCE_TIMEOUT if self._finished else FIRST_INFERENCE_TIMEOUT
            return self._waiting_since is not None and now - self._waiting_since > limit

    def is_late(self, now: float) -> bool:
        with self._lock:
            return self._waiting_since is not None and now - self._waiting_since > LATE_AFTER

    def has_work(self) -> bool:
        with self._lock:
            return self._waiting_since is not None


def detection_events(
    frames: list[dict[str, object]], pipeline_id: int, camera_ids: list[int], ts: float
) -> list[dict[str, object]]:
    """The public events, from what cv_batch in native/cv_ds.cpp writes.

    A frame without inference gives none: its empty list would say that nothing is there.
    """
    return [
        {
            "pipeline_id": pipeline_id,
            "camera_id": camera_ids[int(str(frame["source"]))],
            "ts": ts,
            "frame_id": frame["frame_id"],
            "frame_width": frame["frame_width"],
            "frame_height": frame["frame_height"],
            "detections": frame["detections"],
        }
        for frame in frames
        if frame["inferred"]
    ]


def grid(cameras: int) -> int:
    """Tiles per row and per column of the preview (docs/adr/0004).

    Always as many rows as columns, so that a tile has the shape of the whole picture.
    """
    return math.ceil(math.sqrt(cameras))


def bitrate(width: int, height: int) -> int:
    """Of the preview in bits per second: 4 million for 1280x720, and in step with the size."""
    return min(max(width * height * 4_000_000 // (1280 * 720), 1_000_000), 40_000_000)
