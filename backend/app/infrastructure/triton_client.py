from typing import Protocol

from tritonclient.grpc import InferenceServerClient
from tritonclient.utils import InferenceServerException

from app.core.errors import Unavailable
from app.models.model import ModelStatus


class Triton(Protocol):
    def is_live(self) -> bool: ...

    def server_info(self) -> dict[str, str]:
        """Raises Unavailable."""

    def model_names(self) -> list[str]:
        """Every model in the repository, loaded or not. Raises Unavailable."""

    def model_status(self, name: str, version: str) -> ModelStatus: ...


class TritonClient:
    def __init__(self, url: str, timeout: float) -> None:
        self._timeout = timeout
        # gRPC waits up to two minutes between connection attempts by default. A Triton that
        # comes back should be noticed within seconds.
        self._client = InferenceServerClient(
            url,
            channel_args=[
                ("grpc.initial_reconnect_backoff_ms", 500),
                ("grpc.max_reconnect_backoff_ms", 3000),
            ],
        )

    def is_live(self) -> bool:
        try:
            return bool(self._client.is_server_live(client_timeout=self._timeout))
        except InferenceServerException:
            return False

    def server_info(self) -> dict[str, str]:
        try:
            info = self._client.get_server_metadata(client_timeout=self._timeout)
        except InferenceServerException:
            raise _unavailable() from None
        return {"server_name": info.name, "server_version": info.version}

    def model_names(self) -> list[str]:
        try:
            index = self._client.get_model_repository_index(client_timeout=self._timeout)
        except InferenceServerException:
            raise _unavailable() from None
        return sorted({model.name for model in index.models})

    def model_status(self, name: str, version: str) -> ModelStatus:
        try:
            if self._client.is_model_ready(name, version, client_timeout=self._timeout):
                return ModelStatus.AVAILABLE
        except InferenceServerException:
            pass  # unknown, not loaded or unreachable: the repository index tells which
        try:
            index = self._client.get_model_repository_index(client_timeout=self._timeout)
        except InferenceServerException:
            return ModelStatus.ERROR
        # A model that failed to load is listed without a version.
        listed = {model.version for model in index.models if model.name == name}
        return ModelStatus.ERROR if listed & {0, int(version)} else ModelStatus.MISSING


def _unavailable() -> Unavailable:
    return Unavailable("triton_unavailable", "Triton is not reachable.")
