"""What the supervisor needs to know about the program that handles the video.

The program is started once per run and talks over its standard streams:

* stdin: the start request as one line of JSON. It stays open for orders, one per line:
  `{"type": "display", "min_score": 0.7, "follow": {"camera_id": 1, "track_id": 5}}` marks only
  objects with at least this score, and one more strongly. `follow` is null when none is followed.
  End of file means "stop". So a worker also ends when the supervisor is gone.
* stdout: one JSON object per line:
  `{"type": "started"}` once, when the first frame has been through inference,
  `{"type": "stats", "cameras": [...], "avg_inference_latency_ms": 1.5}` every second,
  `{"type": "events", "events": [...]}`,
  `{"type": "error", "error": "a text that is safe to show"}` before it ends because of a failure.
* stderr: text for the log. A line that begins with `WARNING: ` is logged as a warning.
"""

from pathlib import Path
from typing import Protocol

from corevision_runtime.contract import Start


class Engine(Protocol):
    @property
    def name(self) -> str: ...

    def classes(self, labels_file: str | None) -> list[str]:
        """The class names of a labels file, or the built-in ones. Raises Refused."""

    def prepare(self, start: Start, folder: Path) -> list[str]:
        """Write what the worker needs into the empty `folder` and return its command line.

        Raises Refused. Neither the files nor the command may contain a camera address.
        """
