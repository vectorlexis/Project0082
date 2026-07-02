"""regulatory dynamics

Revision ID: 20260620_0003
Revises: 20260616_0002
Create Date: 2026-06-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260620_0003"
down_revision: str | None = "20260616_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "legal_sources",
        sa.Column("collection", sa.String(32), nullable=False, server_default="legacy_legal"),
    )
    op.create_index("ix_legal_sources_collection", "legal_sources", ["collection"])

    op.add_column(
        "legal_documents",
        sa.Column("collection", sa.String(32), nullable=False, server_default="legacy_legal"),
    )
    op.add_column("legal_documents", sa.Column("published_date_iso", sa.String(32), nullable=True))
    op.add_column("legal_documents", sa.Column("source_tags_json", sa.JSON(), nullable=True))
    op.add_column("legal_documents", sa.Column("normalized_tags_json", sa.JSON(), nullable=True))
    op.create_index("ix_legal_documents_collection", "legal_documents", ["collection"])
    op.create_index("ix_legal_documents_published_date_iso", "legal_documents", ["published_date_iso"])

    op.execute(
        "UPDATE legal_sources SET collection = 'legacy_legal', enabled = 0 "
        "WHERE parser_name IN ('federal_register', 'ecfr', 'eurlex', 'eu_trade')"
    )
    op.execute("UPDATE legal_documents SET collection = 'legacy_legal'")

    op.create_table(
        "regulatory_interests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("include_examples_json", sa.JSON(), nullable=False),
        sa.Column("exclude_examples_json", sa.JSON(), nullable=False),
        sa.Column("priority", sa.String(32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("match_threshold", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ["name", "priority", "enabled"]:
        op.create_index(f"ix_regulatory_interests_{col}", "regulatory_interests", [col])

    op.create_table(
        "regulatory_interest_matches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), nullable=False),
        sa.Column("interest_id", sa.String(36), nullable=False),
        sa.Column("is_match", sa.Boolean(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("relation", sa.String(32), nullable=False),
        sa.Column("importance", sa.String(32), nullable=False),
        sa.Column("include_in_briefing", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(255), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("target_content_hash", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("raw_output", sa.Text(), nullable=True),
        sa.Column("parsed_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["legal_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["interest_id"], ["regulatory_interests.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_id", "interest_id", name="uq_reg_interest_match_doc_interest"),
    )
    for col in [
        "document_id",
        "interest_id",
        "is_match",
        "score",
        "relation",
        "importance",
        "include_in_briefing",
        "input_hash",
        "target_content_hash",
        "status",
        "created_at",
    ]:
        op.create_index(f"ix_regulatory_interest_matches_{col}", "regulatory_interest_matches", [col])
    op.create_index(
        "ix_reg_interest_match_doc_interest",
        "regulatory_interest_matches",
        ["document_id", "interest_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_reg_interest_match_doc_interest", table_name="regulatory_interest_matches")
    op.drop_table("regulatory_interest_matches")
    op.drop_table("regulatory_interests")
    op.drop_index("ix_legal_documents_published_date_iso", table_name="legal_documents")
    op.drop_index("ix_legal_documents_collection", table_name="legal_documents")
    op.drop_column("legal_documents", "normalized_tags_json")
    op.drop_column("legal_documents", "source_tags_json")
    op.drop_column("legal_documents", "published_date_iso")
    op.drop_column("legal_documents", "collection")
    op.drop_index("ix_legal_sources_collection", table_name="legal_sources")
    op.drop_column("legal_sources", "collection")
