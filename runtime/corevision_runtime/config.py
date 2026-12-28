"""Settings from the environment, checked at startup."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parent.parent


@dataclass(frozen=True)
class Config:
    triton_url: str = "triton:8001"
    report_url: str = ""  # empty: send no reports
    labels: Path = Path("/labels")
    templates: Path = ROOT / "templates"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Config":
        host, port = env.get("TRITON_HOST", "triton"), env.get("TRITON_GRPC_PORT", "8001")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", host) or not re.fullmatch(r"[0-9]{1,5}", port):
            raise ValueError("TRITON_HOST must be a host name and TRITON_GRPC_PORT a number")
        report_url = env.get("CV_REPORT_URL", "")
        if report_url and not re.match(r"https?://", report_url):
            raise ValueError("CV_REPORT_URL must start with http:// or https://")
        level = env.get("LOG_LEVEL", "INFO").upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
        return cls(
            triton_url=f"{host}:{port}",
            report_url=report_url,
            labels=Path(env.get("CV_LABELS_DIR", "/labels")),
            templates=Path(env.get("CV_TEMPLATES_DIR", str(ROOT / "templates"))),
            log_level=level,
        )
