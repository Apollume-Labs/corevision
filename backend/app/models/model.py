import enum
from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.infrastructure.database import Base


class ModelStatus(enum.StrEnum):
    """Asked from Triton on every read, not stored."""

    AVAILABLE = "available"
    MISSING = "missing"
    ERROR = "error"


class Model(Base):
    __tablename__ = "models"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(unique=True, index=True)

    triton_model_name: Mapped[str]
    triton_model_version: Mapped[str] = mapped_column(default="1")

    task: Mapped[str] = mapped_column(default="detector")
    labels_file: Mapped[str | None]
    input_shape: Mapped[str | None]
    parser_type: Mapped[str | None]

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now()
    )
