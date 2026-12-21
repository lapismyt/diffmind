"""sprint hardening: ignore patterns, backoff, notification outbox

Revision ID: b2d4e6f8a1c3
Revises: 7f3a1c2b9d10
Create Date: 2026-12-17 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic
revision: str = "b2d4e6f8a1c3"
down_revision: str | None = "7f3a1c2b9d10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracked_pages",
        sa.Column(
            "ignore_patterns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "tracked_pages",
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )

    op.add_column(
        "changes",
        sa.Column(
            "notification_attempts",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column("changes", sa.Column("notification_error", sa.Text(), nullable=True))
    op.add_column(
        "changes",
        sa.Column(
            "notification_next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_changes_pending_notifications",
        "changes",
        ["notified_at", "notification_next_attempt_at"],
    )
    op.create_unique_constraint(
        "uq_changes_page_new_snapshot",
        "changes",
        ["page_id", "new_snapshot_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_changes_page_new_snapshot", "changes", type_="unique")
    op.drop_index("ix_changes_pending_notifications", table_name="changes")
    op.drop_column("changes", "notification_next_attempt_at")
    op.drop_column("changes", "notification_error")
    op.drop_column("changes", "notification_attempts")
    op.drop_column("tracked_pages", "consecutive_failures")
    op.drop_column("tracked_pages", "ignore_patterns")
