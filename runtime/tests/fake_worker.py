"""Stands in for the DeepStream worker: same streams, no video. Usage: fake_worker.py BEHAVIOUR"""

import json
import os
import sys
import time
from typing import Any


def report(**message: Any) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main() -> None:
    behaviour = sys.argv[1]
    if behaviour == "crash_at_once":
        sys.exit(3)
    start = json.loads(sys.stdin.readline())
    cameras = [camera["id"] for camera in start["cameras"]]
    if behaviour == "error":
        # A careless message: the supervisor must mask it.
        report(type="error", error=f"cannot open {start['cameras'][0]['rtsp_url']}")
        sys.exit(1)
    if behaviour == "silent":
        time.sleep(60)
    if behaviour == "noise":
        sys.stdout.write("not a report\n[]\n{}\n")
        for i in range(1000):
            sys.stderr.write(f"line {i} {start['cameras'][0]['rtsp_url']}\n")
        sys.stderr.flush()
    report(type="started")
    event = {"pipeline_id": start["pipeline_id"], "camera_id": cameras[0], "detections": []}
    report(type="events", events=[event])
    report(
        type="stats",
        cameras=[
            {"camera_id": i, "online": True, "reason": None, "fps": 25.0, "frames_dropped": 2}
            for i in cameras
        ],
        avg_inference_latency_ms=12.5,
    )
    if behaviour == "crash":
        time.sleep(0.2)
        os._exit(7)
    if behaviour == "ignores_stop":
        time.sleep(60)
    sys.stdin.read()  # until the supervisor closes it


if __name__ == "__main__":
    main()
