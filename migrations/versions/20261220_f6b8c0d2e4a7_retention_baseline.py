"""retention baseline reset

Revision ID: f6b8c0d2e4a7
Revises: e5a7b9c1d3f6
Create Date: 2026-12-20 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6b8c0d2e4a7"
down_revision: str | None = "e5a7b9c1d3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracked_pages",
        sa.Column(
            "baseline_reset_pending",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("tracked_pages", "baseline_reset_pending")
