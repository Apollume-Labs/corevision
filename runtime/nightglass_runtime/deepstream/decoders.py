"""The part of the main graph that belongs to one camera each: appsrc, decoder, short queue."""

import re
import threading
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

# A damaged stream can make the decoder library wait for ever, also when it is asked to end.
REMOVE_WITHIN = 5.0
_NAME = re.compile(r"(?:in|dec|fresh)(\d+)_(\d+)")


def _keep_open(_pad: Any, info: Any) -> Any:
    """A failed decoder makes its appsrc announce the end of the stream. When no other camera sends,
    the batcher would pass that on and end the whole pipeline."""
    if info.get_event().type == Gst.EventType.EOS:
        return Gst.PadProbeReturn.DROP
    return Gst.PadProbeReturn.OK


class Decoders:
    """Adds and replaces decoders while the graph runs.

    The batcher keeps its input for a camera all the time, so it never notices a replacement.
    Calls for one camera must come one after the other.
    """

    def __init__(self, pipe: Any, mux: Any, decoder: Callable[[str], Any]) -> None:
        self._pipe, self._mux, self._decoder = pipe, mux, decoder
        self._inputs: dict[int, Any] = {}
        self._branches: dict[int, tuple[Any, ...]] = {}
        self._versions: dict[int, int] = {}
        self._lock = threading.Lock()

    def add(self, index: int, codec: str) -> Any:
        """Returns the appsrc to push compressed frames into."""
        with self._lock:
            version = self._versions[index] = self._versions.get(index, 0) + 1
            if index not in self._inputs:
                pad = self._inputs[index] = self._mux.request_pad_simple(f"sink_{index}")
                pad.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, _keep_open)
        suffix = f"{index}_{version}"
        source = Gst.ElementFactory.make("appsrc", f"in{suffix}")
        source.set_property("is-live", True)
        source.set_property("format", Gst.Format.TIME)
        source.set_property("max-buffers", 0)
        source.set_property("max-bytes", 0)
        caps = f"video/x-{codec},stream-format=byte-stream,alignment=au"
        source.set_property("caps", Gst.Caps.from_string(caps))
        decoder = self._decoder(f"dec{suffix}")
        # When inference is late, old frames go instead of piling up.
        fresh = Gst.ElementFactory.make("queue", f"fresh{suffix}")
        Gst.util_set_object_arg(fresh, "leaky", "downstream")
        fresh.set_property("max-size-buffers", 2)
        fresh.set_property("max-size-bytes", 0)
        fresh.set_property("max-size-time", 0)
        branch = (source, decoder, fresh)
        for element in branch:
            self._pipe.add(element)
        source.link(decoder)
        decoder.link(fresh)
        fresh.get_static_pad("src").link(self._inputs[index])
        for element in reversed(branch):
            element.sync_state_with_parent()
        self._branches[index] = branch
        return source

    def remove(self, index: int) -> bool:
        """False if the decoder does not end. It is left behind and keeps its GPU memory, but
        the camera can get a new one."""
        branch = self._branches.pop(index, None)
        if branch is None:
            return True
        # From the end, so that nothing keeps waiting for the element behind it.
        for element in branch:
            element.set_locked_state(True)
        branch[-1].set_state(Gst.State.NULL)
        branch[-1].get_static_pad("src").unlink(self._inputs[index])

        def end() -> None:
            for element in reversed(branch):
                element.set_state(Gst.State.NULL)
            for element in branch:
                self._pipe.remove(element)

        thread = threading.Thread(target=end, daemon=True, name=f"end-decoder-{index}")
        thread.start()
        thread.join(REMOVE_WITHIN)
        return not thread.is_alive()

    def camera_of(self, name: str) -> int | None:
        """The camera that the element with this name works for, None for all other elements."""
        match = _NAME.fullmatch(name)
        return int(match[1]) if match else None

    def is_current(self, name: str) -> bool:
        """False for a decoder that has been replaced: its last errors can arrive late."""
        match = _NAME.fullmatch(name)
        index, version = (int(match[1]), int(match[2])) if match else (-1, 0)
        return index in self._branches and self._versions.get(index) == version
