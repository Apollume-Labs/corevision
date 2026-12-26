import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.infrastructure.database import Base


class CameraStatus(enum.StrEnum):
    UNKNOWN = "unknown"
    ONLINE = "online"
    OFFLINE = "offline"


class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(unique=True, index=True)
    rtsp_url: Mapped[str]
    enabled: Mapped[bool] = mapped_column(default=True)
    tags: Mapped[str | None]

    # Result of the last connection check.
    status: Mapped[CameraStatus] = mapped_column(
        Enum(
            CameraStatus,
            native_enum=False,
            length=16,
            name="camera_status",
            create_constraint=True,
            values_callable=lambda states: [state.value for state in states],
        ),
        default=CameraStatus.UNKNOWN,
        server_default=CameraStatus.UNKNOWN.value,
    )
    status_reason: Mapped[str | None]
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now()
    )
