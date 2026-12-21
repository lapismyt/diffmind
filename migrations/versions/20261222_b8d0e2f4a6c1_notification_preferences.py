"""notification preferences

Revision ID: b8d0e2f4a6c1
Revises: a7c9e1d3f5b2
Create Date: 2026-12-22 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8d0e2f4a6c1"
down_revision: str | None = "a7c9e1d3f5b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "notification_mode",
            sa.String(length=16),
            server_default="instant",
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "digest_hour",
            sa.Integer(),
            server_default="9",
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "digest_weekday",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column("quiet_hours_start", sa.Time(), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("quiet_hours_end", sa.Time(), nullable=True),
    )
    op.create_check_constraint(
        "ck_users_notification_mode",
        "users",
        "notification_mode IN ('instant', 'daily_digest', 'weekly_digest')",
    )
    op.create_check_constraint(
        "ck_users_digest_hour",
        "users",
        "digest_hour BETWEEN 0 AND 23",
    )
    op.create_check_constraint(
        "ck_users_digest_weekday",
        "users",
        "digest_weekday BETWEEN 0 AND 6",
    )
    op.create_check_constraint(
        "ck_users_quiet_hours_pair",
        "users",
        "(quiet_hours_start IS NULL) = (quiet_hours_end IS NULL)",
    )
    op.create_check_constraint(
        "ck_users_quiet_hours_distinct",
        "users",
        "quiet_hours_start IS NULL OR quiet_hours_start <> quiet_hours_end",
    )


def downgrade() -> None:
    op.drop_constraint("ck_users_quiet_hours_distinct", "users", type_="check")
    op.drop_constraint("ck_users_quiet_hours_pair", "users", type_="check")
    op.drop_constraint("ck_users_digest_weekday", "users", type_="check")
    op.drop_constraint("ck_users_digest_hour", "users", type_="check")
    op.drop_constraint("ck_users_notification_mode", "users", type_="check")
    op.drop_column("users", "quiet_hours_end")
    op.drop_column("users", "quiet_hours_start")
    op.drop_column("users", "digest_weekday")
    op.drop_column("users", "digest_hour")
    op.drop_column("users", "notification_mode")
