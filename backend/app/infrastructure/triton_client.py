from collections.abc import Callable
from typing import Any, Protocol

from tritonclient.grpc import InferenceServerClient
from tritonclient.utils import InferenceServerException

from app.core.errors import Unavailable
from app.models.model import ModelStatus

NOT_CLASSES = 5  # numbers in a row of a YOLOX output before those of the classes


class Triton(Protocol):
    def is_live(self) -> bool: ...

    def server_info(self) -> dict[str, str]:
        """Raises Unavailable."""

    def model_statuses(self) -> dict[tuple[str, str], ModelStatus]:
        """By name and version, everything in the repository, loaded or not. Raises Unavailable."""

    def class_count(self, name: str, version: str) -> int | None:
        """How many classes a loaded model can tell apart. None when it does not say."""


class TritonClient:
    def __init__(self, url: str, timeout: float) -> None:
        self._url = url
        self._timeout = timeout
        self._client: InferenceServerClient | None = None

    def is_live(self) -> bool:
        try:
            return bool(self._ask(lambda client, timeout: client.is_server_live(**timeout)))
        except Unavailable:
            return False

    def server_info(self) -> dict[str, str]:
        info = self._ask(lambda client, timeout: client.get_server_metadata(**timeout))
        return {"server_name": info.name, "server_version": info.version}

    def model_statuses(self) -> dict[tuple[str, str], ModelStatus]:
        index = self._ask(lambda client, timeout: client.get_model_repository_index(**timeout))
        return {
            (model.name, model.version): ModelStatus.AVAILABLE
            if model.state == "READY"
            else ModelStatus.ERROR
            for model in index.models
        }

    def class_count(self, name: str, version: str) -> int | None:
        about = self._ask(
            lambda client, timeout: client.get_model_metadata(name, version, **timeout)
        )
        if len(about.outputs) != 1:
            return None
        # One row for each place in the picture: the box, how sure it is, and one number per class.
        shape = about.outputs[0].shape
        last = int(shape[-1]) if shape else 0
        return last - NOT_CLASSES if last > NOT_CLASSES else None

    def _ask(self, question: Callable[[Any, dict[str, float]], Any]) -> Any:
        client = self._client
        if client is None:
            # Its own connection pool, or gRPC would hand back the connection that just failed.
            client = InferenceServerClient(
                self._url, channel_args=[("grpc.use_local_subchannel_pool", 1)]
            )
            self._client = client
        try:
            return question(client, {"client_timeout": self._timeout})
        except InferenceServerException:
            # gRPC waits longer and longer between attempts, up to two minutes. A new client
            # tries at once. Not closed here: another request may still be using it.
            if self._client is client:
                self._client = None
            raise _unavailable() from None


def _unavailable() -> Unavailable:
    return Unavailable(
        "triton_unavailable",
        "Triton is not reachable. Detection needs an NVIDIA graphics card and the start with "
        "--profile gpu.",
    )
