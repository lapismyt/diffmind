"""group refresh sessions into token families

Revision ID: f4c6e8a0b2d4
Revises: a1c3e5f7b9d2
Create Date: 2026-12-28 09:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4c6e8a0b2d4"
down_revision: str | None = "a1c3e5f7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "refresh_sessions",
        sa.Column("family_id", sa.Uuid(), nullable=True),
    )
    op.execute("UPDATE refresh_sessions SET family_id = id WHERE family_id IS NULL")
    op.alter_column("refresh_sessions", "family_id", nullable=False)
    op.create_index(
        "ix_refresh_sessions_family_id",
        "refresh_sessions",
        ["family_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_refresh_sessions_family_id", table_name="refresh_sessions")
    op.drop_column("refresh_sessions", "family_id")
