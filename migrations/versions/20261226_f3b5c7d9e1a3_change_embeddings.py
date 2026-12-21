"""change embeddings for semantic search

Revision ID: f3b5c7d9e1a3
Revises: e2a4b6c8d0f2
Create Date: 2026-12-26 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "f3b5c7d9e1a3"
down_revision: str | None = "e2a4b6c8d0f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column(
        "changes",
        sa.Column(
            "embedding_attempts",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "changes",
        sa.Column("embedding_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "changes",
        sa.Column(
            "embedding_next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_changes_pending_embeddings",
        "changes",
        ["embedding_attempts", "embedding_next_attempt_at"],
    )
    op.create_table(
        "change_embeddings",
        sa.Column(
            "change_id",
            sa.Integer(),
            sa.ForeignKey("changes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("change_embeddings")
    op.drop_index("ix_changes_pending_embeddings", table_name="changes")
    op.drop_column("changes", "embedding_next_attempt_at")
    op.drop_column("changes", "embedding_error")
    op.drop_column("changes", "embedding_attempts")
    op.execute("DROP EXTENSION IF EXISTS vector")
