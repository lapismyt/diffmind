"""notification channels and page alert conditions

Revision ID: 4066cb365c29
Revises: 07f7f6df8946
Create Date: 2026-12-27 03:00:53.150291+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "4066cb365c29"
down_revision: str | None = "07f7f6df8946"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracked_pages",
        sa.Column(
            "alert_condition",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "email_notifications_enabled",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column("webhook_url", sa.String(length=2048), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("webhook_secret", sa.String(length=256), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "webhook_secret")
    op.drop_column("users", "webhook_url")
    op.drop_column("users", "email_notifications_enabled")
    op.drop_column("tracked_pages", "alert_condition")
