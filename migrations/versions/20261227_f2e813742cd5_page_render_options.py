"""page render options

Revision ID: f2e813742cd5
Revises: f4c6e8a0b2d4
Create Date: 2026-12-27 02:50:15.209717+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2e813742cd5"
down_revision: str | None = "f4c6e8a0b2d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracked_pages",
        sa.Column("wait_for_selector", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "tracked_pages",
        sa.Column(
            "wait_after_load_ms",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "tracked_pages",
        sa.Column(
            "scroll_page",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_tracked_pages_wait_after_load_ms",
        "tracked_pages",
        "wait_after_load_ms BETWEEN 0 AND 15000",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_tracked_pages_wait_after_load_ms",
        "tracked_pages",
        type_="check",
    )
    op.drop_column("tracked_pages", "scroll_page")
    op.drop_column("tracked_pages", "wait_after_load_ms")
    op.drop_column("tracked_pages", "wait_for_selector")
