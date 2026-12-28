"""change embedding hnsw index

Revision ID: 3a4c73b9e3cf
Revises: f2e813742cd5
Create Date: 2026-12-27 02:55:39.613697+00:00

"""

from collections.abc import Sequence

from alembic import op
from pgvector.sqlalchemy import Vector

# revision identifiers, used by Alembic.
revision: str = "3a4c73b9e3cf"
down_revision: str | None = "f2e813742cd5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Embeddings computed with a different provider dimension cannot be cast to
    # vector(1536); drop them so they are regenerated after the upgrade.
    op.execute("DELETE FROM change_embeddings WHERE vector_dims(embedding) <> 1536")
    op.alter_column(
        "change_embeddings",
        "embedding",
        existing_type=Vector(),
        type_=Vector(1536),
        existing_nullable=False,
    )
    op.create_index(
        "ix_change_embeddings_embedding_hnsw",
        "change_embeddings",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index(
        "ix_change_embeddings_embedding_hnsw",
        table_name="change_embeddings",
    )
    op.alter_column(
        "change_embeddings",
        "embedding",
        existing_type=Vector(1536),
        type_=Vector(),
        existing_nullable=False,
    )
