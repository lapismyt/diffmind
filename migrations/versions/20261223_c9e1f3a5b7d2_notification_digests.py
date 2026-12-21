"""notification digests

Revision ID: c9e1f3a5b7d2
Revises: b8d0e2f4a6c1
Create Date: 2026-12-23 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9e1f3a5b7d2"
down_revision: str | None = "b8d0e2f4a6c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notification_digests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("period_date", sa.Date(), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "change_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
        ),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('daily', 'weekly')",
            name="ck_notification_digests_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'sent', 'empty', 'failed')",
            name="ck_notification_digests_status",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_notification_digests_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_notification_digests"),
        sa.UniqueConstraint(
            "user_id",
            "period_date",
            name="uq_notification_digests_user_period",
        ),
    )
    op.create_index(
        "ix_notification_digests_user_id",
        "notification_digests",
        ["user_id"],
    )
    op.create_index(
        "ix_notification_digests_pending",
        "notification_digests",
        ["status", "next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_notification_digests_pending",
        table_name="notification_digests",
    )
    op.drop_index(
        "ix_notification_digests_user_id",
        table_name="notification_digests",
    )
    op.drop_table("notification_digests")
