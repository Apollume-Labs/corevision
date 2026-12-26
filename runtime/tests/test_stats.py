import sys
import threading

import pytest

from nightglass_runtime.deepstream.stats import (
    CameraStats,
    InferenceTimer,
    bitrate,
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
        timer.leave(i, now=1.0 + duration, inferred=True)
    timer.enter(2, now=1.0)
    timer.leave(2, now=1.0, inferred=False)  # skipped by infer_interval: says nothing
    assert timer.average_ms(2.0) == pytest.approx(20)
    assert timer.average_ms(12.0) is None  # too long ago
    timer.leave(99, now=2.0, inferred=True)  # never entered


def test_inference_that_stops_answering() -> None:
    timer = InferenceTimer()
    assert not timer.is_stuck(100.0)
    timer.enter(1, now=100.0)
    assert not timer.is_stuck(124.0)  # the first request may take longer
    assert timer.is_stuck(126.0)
    timer.leave(1, now=127.0, inferred=True)
    assert not timer.is_stuck(500.0)  # no work, no silence
    timer.enter(2, now=500.0)
    timer.enter(3, now=501.0)
    assert not timer.is_stuck(514.0)
    assert timer.is_stuck(516.0)
    timer.leave(2, now=516.0, inferred=True)
    assert not timer.is_stuck(530.0)  # it went on
    assert timer.is_stuck(532.0)


def test_late_inference() -> None:
    timer = InferenceTimer()
    assert not timer.is_late(100.0)
    timer.enter(1, now=100.0)
    assert not timer.is_late(100.5)
    assert timer.is_late(101.5)
    timer.leave(1, now=102.0, inferred=True)
    assert not timer.is_late(200.0)


def test_a_hang_is_seen_whatever_the_order_of_the_threads() -> None:
    """Batches enter in one thread while others leave in a second one."""
    timer = InferenceTimer()
    count = 20_000

    def enter() -> None:
        for i in range(count):
            timer.enter(i, now=1.0)

    def leave() -> None:
        for i in range(count):
            timer.leave(i, now=1.0, inferred=True)

    threads = [threading.Thread(target=enter), threading.Thread(target=leave)]
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        sys.setswitchinterval(interval)
    timer.enter(count, now=2.0)
    assert timer.is_stuck(100.0)


def test_events() -> None:
    boxes = [{"xyxy": [1.0, 2.0, 3.0, 4.0], "score": 0.9, "class": "bus", "track_id": None}]
    size = {"frame_width": 1920, "frame_height": 1080}
    seen, unseen = {"inferred": True}, {"inferred": False}
    frames: list[dict[str, object]] = [
        {"source": 1, "pts": 5, "frame_id": 8, "detections": boxes} | size | seen,
        {"source": 0, "pts": 5, "frame_id": 9, "detections": []} | size | seen,
        {"source": 0, "pts": 6, "frame_id": 10, "detections": []} | size | unseen,
    ]
    # A frame that inference has not seen must not say that nothing is there.
    events = detection_events(frames, pipeline_id=7, camera_ids=[30, 40], ts=12.5)
    assert len(events) == 2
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
    ("cameras", "side"),
    [(1, 1), (2, 2), (4, 2), (5, 3), (9, 3), (10, 4), (64, 8)],
)
def test_grid(cameras: int, side: int) -> None:
    assert grid(cameras) == side


def test_a_larger_picture_gets_more_bits() -> None:
    assert bitrate(1280, 720) == 4_000_000
    assert bitrate(1920, 1080) == 9_000_000
    assert bitrate(128, 128) == 1_000_000
    assert bitrate(7680, 4320) == 40_000_000
