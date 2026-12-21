"""pages, snapshots, changes and telegram linking

Revision ID: 7f3a1c2b9d10
Revises: 98101c341485
Create Date: 2026-12-16 12:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "7f3a1c2b9d10"
down_revision: str | None = "98101c341485"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("tg_link_code", sa.String(length=128), nullable=True)
    )
    op.add_column(
        "users",
        sa.Column("tg_link_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint("uq_users_tg_link_code", "users", ["tg_link_code"])

    op.create_table(
        "tracked_pages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("selector", sa.String(length=512), nullable=True),
        sa.Column(
            "interval_seconds", sa.Integer(), server_default="3600", nullable=False
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "next_check_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_tracked_pages_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tracked_pages"),
    )
    op.create_index("ix_tracked_pages_user_id", "tracked_pages", ["user_id"])
    op.create_index(
        "ix_tracked_pages_due", "tracked_pages", ["is_active", "next_check_at"]
    )

    op.create_table(
        "snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("page_id", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["tracked_pages.id"],
            name="fk_snapshots_page_id_tracked_pages",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_snapshots"),
    )
    op.create_index("ix_snapshots_page_id", "snapshots", ["page_id"])
    op.create_index("ix_snapshots_page_fetched", "snapshots", ["page_id", "fetched_at"])

    op.create_table(
        "changes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("page_id", sa.Integer(), nullable=False),
        sa.Column("old_snapshot_id", sa.Integer(), nullable=False),
        sa.Column("new_snapshot_id", sa.Integer(), nullable=False),
        sa.Column("diff", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["new_snapshot_id"],
            ["snapshots.id"],
            name="fk_changes_new_snapshot_id_snapshots",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["old_snapshot_id"],
            ["snapshots.id"],
            name="fk_changes_old_snapshot_id_snapshots",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["tracked_pages.id"],
            name="fk_changes_page_id_tracked_pages",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_changes"),
    )
    op.create_index("ix_changes_page_id", "changes", ["page_id"])
    op.create_index("ix_changes_page_created", "changes", ["page_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_changes_page_created", table_name="changes")
    op.drop_index("ix_changes_page_id", table_name="changes")
    op.drop_table("changes")
    op.drop_index("ix_snapshots_page_fetched", table_name="snapshots")
    op.drop_index("ix_snapshots_page_id", table_name="snapshots")
    op.drop_table("snapshots")
    op.drop_index("ix_tracked_pages_due", table_name="tracked_pages")
    op.drop_index("ix_tracked_pages_user_id", table_name="tracked_pages")
    op.drop_table("tracked_pages")
    op.drop_constraint("uq_users_tg_link_code", "users", type_="unique")
    op.drop_column("users", "tg_link_expires_at")
    op.drop_column("users", "tg_link_code")
