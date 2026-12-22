"""page organization

Revision ID: a1c3e5f7b9d2
Revises: f3b5c7d9e1a3
Create Date: 2026-12-27 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f7b9d2"
down_revision: str | None = "f3b5c7d9e1a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "folders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_folders_user_id", "folders", ["user_id"])
    op.create_index(
        "uq_folders_user_name_lower",
        "folders",
        ["user_id", sa.text("lower(name)")],
        unique=True,
    )
    op.add_column(
        "tracked_pages",
        sa.Column("display_name", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "tracked_pages",
        sa.Column(
            "folder_id",
            sa.Integer(),
            sa.ForeignKey("folders.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_tracked_pages_user_folder",
        "tracked_pages",
        ["user_id", "folder_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_tracked_pages_user_folder", table_name="tracked_pages")
    op.drop_column("tracked_pages", "folder_id")
    op.drop_column("tracked_pages", "display_name")
    op.drop_index("uq_folders_user_name_lower", table_name="folders")
    op.drop_index("ix_folders_user_id", table_name="folders")
    op.drop_table("folders")
