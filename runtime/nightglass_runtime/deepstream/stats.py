"""What the worker counts and reports. No GStreamer here, so it can be tested anywhere."""

import math
from collections import deque

OFFLINE_AFTER = 5.0  # seconds without a frame
WINDOW = 10  # seconds that rates and latencies are averaged over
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
    """How long batches stay in nvinferserver, and whether they still come out."""

    def __init__(self) -> None:
        self._inside: dict[int, float] = {}
        self._times: deque[tuple[float, float]] = deque(maxlen=10_000)
        self._waiting_since: float | None = None

    def enter(self, pts: int, now: float) -> None:
        if not self._inside:
            self._waiting_since = now
        elif len(self._inside) > 1000:
            self._inside.clear()
        self._inside[pts] = now

    def leave(self, pts: int, now: float) -> None:
        if (entered := self._inside.pop(pts, None)) is not None:
            self._times.append((now, (now - entered) * 1000))
        self._waiting_since = now if self._inside else None

    def average_ms(self, now: float) -> float | None:
        times = [ms for when, ms in list(self._times) if when > now - WINDOW]
        return round(sum(times) / len(times), 2) if times else None

    def silent_for(self, now: float) -> float:
        """Seconds that inference has been given work without finishing any."""
        return now - self._waiting_since if self._waiting_since is not None else 0.0


def detection_events(
    frames: list[dict[str, object]], pipeline_id: int, camera_ids: list[int], ts: float
) -> list[dict[str, object]]:
    """The public events, from what ng_batch_json in native/ng_ds.cpp writes."""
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
    ]


def grid(cameras: int) -> tuple[int, int]:
    """Rows and columns of the preview (docs/adr/0004)."""
    columns = math.ceil(math.sqrt(cameras))
    return math.ceil(cameras / columns), columns
