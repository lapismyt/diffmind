"""user timezone

Revision ID: e5a7b9c1d3f6
Revises: d4f6a8b0c2e5
Create Date: 2026-12-19 12:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5a7b9c1d3f6"
down_revision: str | None = "d4f6a8b0c2e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("timezone", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "timezone")
