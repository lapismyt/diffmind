"""page notification toggle

Revision ID: d1f5a7c9e3b4
Revises: c9e1f3a5b7d2
Create Date: 2026-12-24 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1f5a7c9e3b4"
down_revision: str | None = "c9e1f3a5b7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracked_pages",
        sa.Column(
            "notify_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("tracked_pages", "notify_enabled")
