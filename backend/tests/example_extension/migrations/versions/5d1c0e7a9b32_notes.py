"""notes about cameras"""

import sqlalchemy as sa

from alembic import op

revision = "5d1c0e7a9b32"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notes_notes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "camera_id",
            sa.Integer(),
            sa.ForeignKey("cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("note", sa.String(), nullable=False),
        sa.Column("keep", sa.Boolean(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("notes_notes")
