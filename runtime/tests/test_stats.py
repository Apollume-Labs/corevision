import pytest

from nightglass_runtime.deepstream.stats import (
    CameraStats,
    InferenceTimer,
    detection_events,
    grid,
)

FRAME = 40_000_000  # ns, 25 frames per second


def test_frames_that_never_came_out_are_counted() -> None:
    stats = CameraStats(3)
    for i in range(10):
        stats.sent(i * FRAME)
    for i in (0, 1, 4, 5, 9):
        stats.came_out(i * FRAME, now=1.0)
    assert (stats.done, stats.dropped) == (5, 5)


def test_frame_rate_over_the_last_seconds() -> None:
    stats = CameraStats(3)
    now = 100.0
    assert stats.report(now, "cannot connect") == {
        "camera_id": 3,
        "online": False,
        "reason": "cannot connect",
        "fps": 0.0,
        "frames_dropped": 0,
    }
    for second in range(1, 31):
        for i in range(25 if second > 15 else 10):
            stats.came_out(i, now + second)
        report = stats.report(now + second, None)
    assert report["fps"] == 25.0
    assert (report["online"], report["reason"]) == (True, None)


def test_a_camera_is_offline_after_five_seconds() -> None:
    stats = CameraStats(3)
    stats.came_out(0, now=10.0)
    assert stats.report(14.9, "no video received")["online"] is True
    late = stats.report(15.0, "no video received")
    assert (late["online"], late["reason"], late["fps"]) == (False, "no video received", 0.0)


def test_inference_times() -> None:
    timer = InferenceTimer()
    assert timer.average_ms(0.0) is None
    for i, duration in enumerate((0.010, 0.030)):
        timer.enter(i, now=1.0)
        timer.leave(i, now=1.0 + duration)
    assert timer.average_ms(2.0) == pytest.approx(20)
    assert timer.average_ms(12.0) is None  # too long ago
    timer.leave(99, now=2.0)  # never entered


def test_inference_that_stops_answering() -> None:
    timer = InferenceTimer()
    assert timer.silent_for(100.0) == 0
    timer.enter(1, now=100.0)
    timer.leave(1, now=100.1)
    assert timer.silent_for(500.0) == 0  # no work, no silence
    timer.enter(2, now=500.0)
    timer.enter(3, now=501.0)
    assert timer.silent_for(510.0) == 10
    timer.leave(2, now=510.0)
    assert timer.silent_for(512.0) == 2


def test_events() -> None:
    boxes = [{"xyxy": [1.0, 2.0, 3.0, 4.0], "score": 0.9, "class": "bus", "track_id": None}]
    size = {"frame_width": 1920, "frame_height": 1080}
    frames: list[dict[str, object]] = [
        {"source": 1, "pts": 5, "frame_id": 8, "detections": boxes} | size,
        {"source": 0, "pts": 5, "frame_id": 9, "detections": []} | size,
    ]
    events = detection_events(frames, pipeline_id=7, camera_ids=[30, 40], ts=12.5)
    assert events[0] == {
        "pipeline_id": 7,
        "camera_id": 40,
        "ts": 12.5,
        "frame_id": 8,
        "frame_width": 1920,
        "frame_height": 1080,
        "detections": boxes,
    }
    assert (events[1]["camera_id"], events[1]["detections"]) == (30, [])


@pytest.mark.parametrize(
    ("cameras", "rows_and_columns"),
    [(1, (1, 1)), (2, (1, 2)), (3, (2, 2)), (4, (2, 2)), (5, (2, 3)), (7, (3, 3)), (64, (8, 8))],
)
def test_grid(cameras: int, rows_and_columns: tuple[int, int]) -> None:
    assert grid(cameras) == rows_and_columns
