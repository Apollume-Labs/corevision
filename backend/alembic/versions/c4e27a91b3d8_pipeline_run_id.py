"""number the runs of a pipeline

Revision ID: c4e27a91b3d8
Revises: 8b1f0c6d2a47
Create Date: 2026-12-26
"""

import sqlalchemy as sa

from alembic import op

revision = "c4e27a91b3d8"
down_revision = "8b1f0c6d2a47"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pipelines", sa.Column("run_id", sa.Integer(), nullable=False, server_default="0")
    )


def downgrade() -> None:
    op.drop_column("pipelines", "run_id")
