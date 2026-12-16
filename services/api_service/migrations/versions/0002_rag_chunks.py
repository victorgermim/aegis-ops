"""Add runbook_chunks table with pgvector and PostgreSQL Full-Text Search (tsvector + GIN).

Revision ID: 0002_rag_chunks
Revises: 0001_initial_schema
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_rag_chunks"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "runbook_chunks",
        sa.Column("chunk_id", sa.String(length=128), primary_key=True),
        sa.Column("source", sa.String(length=256), nullable=False),
        sa.Column("service", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("tags", postgresql.JSONB(), nullable=False),
        sa.Column("heading", sa.String(length=256), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.String(length=64), nullable=False),
        sa.Column("embedding_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute("ALTER TABLE runbook_chunks ADD COLUMN embedding vector(768) NOT NULL")
    op.execute(
        "ALTER TABLE runbook_chunks ADD COLUMN search_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', coalesce(heading, '') || ' ' || content)) STORED"
    )
    op.create_index("ix_runbook_chunks_service", "runbook_chunks", ["service"])
    op.create_index("ix_runbook_chunks_severity", "runbook_chunks", ["severity"])
    op.execute("CREATE INDEX ix_runbook_chunks_tsv ON runbook_chunks USING GIN (search_tsv)")
    op.execute(
        "CREATE INDEX ix_runbook_chunks_embedding ON runbook_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.drop_table("runbook_chunks")
