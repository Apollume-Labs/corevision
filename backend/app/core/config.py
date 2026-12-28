"""All settings, read once from environment variables. See .env.example."""

import re
from ipaddress import IPv4Network, IPv6Network
from typing import Annotated, Literal, Self

from pydantic import (
    BeforeValidator,
    Field,
    HttpUrl,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

Port = Annotated[int, Field(ge=1, le=65535)]
OutputPort = Annotated[int, Field(ge=1024, le=65535)]


def _split(value: object) -> object:
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    return value


# postgresql://user:password@ and one more @, so the password goes on after the first one. Read as a
# URL, the rest of it would become the host name, which is shown in errors.
_AT_IN_PASSWORD = re.compile(r"[^:]+://[^:/]*:[^@]*@[^@]*@")

StringTuple = Annotated[tuple[str, ...], NoDecode, BeforeValidator(_split)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True, frozen=True)

    database_url: SecretStr
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    sql_echo: bool = False
    # The page /docs. Its script comes from a public server, see SECURITY.md.
    api_docs: bool = False

    # Names under which browsers and other services reach the API.
    allowed_hosts: StringTuple = ("localhost", "127.0.0.1", "::1", "backend")
    # Addresses of web pages that reach the API through a proxy which changes the Host header.
    # This does not turn on CORS: a browser still blocks pages that call the API directly.
    allowed_origins: StringTuple = ()

    triton_host: str = "triton"
    triton_grpc_port: Port = 8001
    triton_timeout_seconds: float = Field(default=3, gt=0, le=30)

    # The video runtime's own API. It has no login, so its port is never published.
    runtime_url: HttpUrl = HttpUrl("http://runtime:8080")
    # Where the backend finds the previews (MediaMTX). No login there either.
    media_webrtc_url: HttpUrl = HttpUrl("http://media:8889")
    media_hls_url: HttpUrl = HttpUrl("http://media:8888")

    camera_check_timeout_seconds: float = Field(default=5, gt=0, le=8)
    # Private networks only: the backend connects to addresses that API users choose.
    camera_allowed_networks: Annotated[
        tuple[IPv4Network | IPv6Network, ...], NoDecode, BeforeValidator(_split)
    ] = (
        IPv4Network("10.0.0.0/8"),
        IPv4Network("172.16.0.0/12"),
        IPv4Network("192.168.0.0/16"),
        IPv6Network("fc00::/7"),
    )

    output_rtsp_port_min: OutputPort = 8601
    output_rtsp_port_max: OutputPort = 8620

    @field_validator("database_url")
    @classmethod
    def _postgres_url(cls, value: SecretStr) -> SecretStr:
        if _AT_IN_PASSWORD.match(value.get_secret_value()):
            raise ValueError(
                "has an @ in the password. With Compose, use only letters, digits, - and _ in "
                "POSTGRES_PASSWORD. In a DATABASE_URL of your own, write it as %40"
            )
        try:
            backend = make_url(value.get_secret_value()).get_backend_name()
        except (ArgumentError, ValueError):
            backend = ""
        if backend != "postgresql":
            raise ValueError("must look like postgresql://user:password@host:5432/database")
        return value

    @model_validator(mode="after")
    def _port_range(self) -> Self:
        if self.output_rtsp_port_min > self.output_rtsp_port_max:
            raise ValueError("OUTPUT_RTSP_PORT_MIN must not be above OUTPUT_RTSP_PORT_MAX")
        return self

    @property
    def triton_url(self) -> str:
        return f"{self.triton_host}:{self.triton_grpc_port}"


def load_settings() -> Settings:
    """Read the settings, or stop the program with a message that names each wrong variable."""
    try:
        return Settings()
    except ValidationError as error:
        problems = [
            f"  {str(e['loc'][0]).upper() + ': ' if e['loc'] else ''}{e['msg']}"
            for e in error.errors(include_input=False, include_url=False)
        ]
        raise SystemExit("Invalid configuration:\n" + "\n".join(problems)) from None
