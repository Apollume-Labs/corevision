"""pipeline relations, camera status, last_error

Revision ID: 8b1f0c6d2a47
Revises: 3c9844875b64
Create Date: 2026-12-26
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "8b1f0c6d2a47"
down_revision = "3c9844875b64"
branch_labels = None
depends_on = None

DEFAULTS = {
    "infer_interval": "0",
    "threshold": "0.5",
    "tracker_enabled": "true",
    "width": "1280",
    "height": "720",
}


def upgrade() -> None:
    op.add_column(
        "cameras", sa.Column("status", sa.String(16), nullable=False, server_default="unknown")
    )
    op.create_check_constraint(
        "camera_status", "cameras", "status IN ('unknown', 'online', 'offline')"
    )
    op.add_column("cameras", sa.Column("status_reason", sa.String()))
    op.add_column("cameras", sa.Column("checked_at", sa.DateTime(timezone=True)))

    op.create_table(
        "pipeline_cameras",
        sa.Column("pipeline_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("camera_id", sa.Integer()),
        sa.Column("missing_camera", sa.String()),
        sa.PrimaryKeyConstraint("pipeline_id", "position"),
        sa.ForeignKeyConstraint(["pipeline_id"], ["pipelines.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("pipeline_id", "camera_id", name="uq_pipeline_cameras_camera"),
    )
    op.create_index("ix_pipeline_cameras_camera_id", "pipeline_cameras", ["camera_id"])
    op.add_column("pipelines", sa.Column("missing_model", sa.String()))
    op.add_column("pipelines", sa.Column("last_error", sa.String()))
    op.alter_column("pipelines", "model_id", nullable=True)

    _carry_over()

    for column, default in DEFAULTS.items():
        op.execute(f"UPDATE pipelines SET {column} = {default} WHERE {column} IS NULL")  # noqa: S608
        op.alter_column("pipelines", column, nullable=False)
    op.alter_column("pipelines", "output_rtsp_port", nullable=False)
    for table in ("cameras", "models", "pipelines"):
        op.execute(f"UPDATE {table} SET created_at = now() WHERE created_at IS NULL")  # noqa: S608
        op.alter_column(table, "created_at", nullable=False)

    op.create_foreign_key(
        "pipelines_model_id_fkey",
        "pipelines",
        "models",
        ["model_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_pipelines_model_id", "pipelines", ["model_id"])
    op.create_unique_constraint("uq_pipelines_output_rtsp_port", "pipelines", ["output_rtsp_port"])
    op.drop_column("pipelines", "camera_ids")


def _carry_over() -> None:
    db = op.get_bind()
    # Earlier versions recorded RUNNING without running anything.
    db.execute(
        sa.text(
            "UPDATE pipelines SET state = 'STOPPED', container_id = NULL"
            " WHERE state IN ('STARTING', 'RUNNING', 'STOPPING')"
        )
    )
    db.execute(
        sa.text(
            "UPDATE pipelines SET missing_model = 'id ' || model_id, model_id = NULL"
            " WHERE model_id NOT IN (SELECT id FROM models)"
        )
    )

    cameras = set(db.execute(sa.text("SELECT id FROM cameras")).scalars())
    pipelines = db.execute(
        sa.text("SELECT id, camera_ids, batch_size, output_rtsp_port FROM pipelines ORDER BY id")
    ).all()
    ports: dict[int, int] = {}
    for pipeline in pipelines:
        port = pipeline.output_rtsp_port
        if port and 1024 <= port <= 65535 and port not in ports.values():
            ports[pipeline.id] = port
    free = (port for port in range(8554, 65536) if port not in ports.values())
    for pipeline in pipelines:
        if pipeline.id not in ports:
            ports[pipeline.id] = next(free)
        camera_ids = pipeline.camera_ids or []
        # A downgrade writes 0 for each deleted camera.
        places = [c for i, c in enumerate(camera_ids) if c == 0 or c not in camera_ids[:i]]
        for position, camera_id in enumerate(places):
            exists = camera_id in cameras
            db.execute(
                sa.text(
                    "INSERT INTO pipeline_cameras VALUES (:pipeline, :position, :camera, :missing)"
                ),
                {
                    "pipeline": pipeline.id,
                    "position": position,
                    "camera": camera_id if exists else None,
                    "missing": None if exists else f"id {camera_id}",
                },
            )
        # The number of cameras used to be stored as the default batch size.
        automatic = pipeline.batch_size == len(camera_ids)
        db.execute(
            sa.text(
                "UPDATE pipelines SET batch_size = :batch, output_rtsp_port = :port WHERE id = :id"
            ),
            {
                "id": pipeline.id,
                "port": ports[pipeline.id],
                "batch": None if automatic else pipeline.batch_size,
            },
        )


def downgrade() -> None:
    op.add_column("pipelines", sa.Column("camera_ids", sa.JSON()))
    db = op.get_bind()
    for pipeline_id, batch_size in db.execute(
        sa.text("SELECT id, batch_size FROM pipelines")
    ).all():
        camera_ids = list(
            db.execute(
                sa.text(
                    "SELECT coalesce(camera_id, 0) FROM pipeline_cameras"
                    " WHERE pipeline_id = :id ORDER BY position"
                ),
                {"id": pipeline_id},
            ).scalars()
        )
        db.execute(
            sa.text("UPDATE pipelines SET camera_ids = :ids, batch_size = :batch WHERE id = :id"),
            {
                "id": pipeline_id,
                "ids": json.dumps(camera_ids),
                "batch": batch_size or len(camera_ids) or None,
            },
        )
    op.alter_column("pipelines", "camera_ids", nullable=False)

    op.drop_constraint("uq_pipelines_output_rtsp_port", "pipelines")
    op.drop_index("ix_pipelines_model_id", "pipelines")
    op.drop_constraint("pipelines_model_id_fkey", "pipelines")
    # The old schema cannot say "no model"; id 0 never exists.
    op.execute("UPDATE pipelines SET model_id = 0 WHERE model_id IS NULL")
    op.alter_column("pipelines", "model_id", nullable=False)
    for table in ("cameras", "models", "pipelines"):
        op.alter_column(table, "created_at", nullable=True)
    for column in ("output_rtsp_port", *DEFAULTS):
        op.alter_column("pipelines", column, nullable=True)
    op.drop_column("pipelines", "last_error")
    op.drop_column("pipelines", "missing_model")
    op.drop_table("pipeline_cameras")
    op.drop_column("cameras", "checked_at")
    op.drop_column("cameras", "status_reason")
    op.drop_constraint("camera_status", "cameras")
    op.drop_column("cameras", "status")
