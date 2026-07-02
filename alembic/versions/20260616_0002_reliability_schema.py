"""reliability schema

Revision ID: 20260616_0002
Revises: 20260616_0001
Create Date: 2026-06-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260616_0002"
down_revision: str | None = "20260616_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "csl_subjects",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("subject_key", sa.String(64), nullable=False),
        sa.Column("primary_name", sa.String(1000), nullable=True),
        sa.Column("normalized_primary_name", sa.String(1000), nullable=True),
        sa.Column("subject_type", sa.String(64), nullable=False),
        sa.Column("country_primary", sa.String(255), nullable=True),
        sa.Column("aggregation_method", sa.String(64), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in [
        "subject_key",
        "primary_name",
        "normalized_primary_name",
        "subject_type",
        "country_primary",
        "aggregation_method",
        "last_seen_at",
    ]:
        op.create_index(f"ix_csl_subjects_{col}", "csl_subjects", [col])

    op.create_table(
        "csl_subject_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("subject_id", sa.String(36), nullable=False),
        sa.Column("record_id", sa.String(36), nullable=False),
        sa.Column("match_method", sa.String(64), nullable=False),
        sa.Column("match_key", sa.String(1000), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["subject_id"], ["csl_subjects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["record_id"], ["csl_records.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("record_id", name="uq_csl_subject_record_record"),
        sa.UniqueConstraint("subject_id", "record_id", name="uq_csl_subject_record_subject_record"),
    )
    for col in ["subject_id", "record_id", "match_method", "match_key"]:
        op.create_index(f"ix_csl_subject_records_{col}", "csl_subject_records", [col])

    op.create_table(
        "csl_subject_manual_enrichments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("subject_id", sa.String(36), nullable=False),
        sa.Column("chinese_name", sa.String(1000), nullable=True),
        sa.Column("unified_social_credit_code", sa.String(255), nullable=True),
        sa.Column("taxpayer_id", sa.String(255), nullable=True),
        sa.Column("registration_number", sa.String(255), nullable=True),
        sa.Column("legal_representative", sa.String(500), nullable=True),
        sa.Column("business_scope", sa.Text(), nullable=True),
        sa.Column("parent_company", sa.String(1000), nullable=True),
        sa.Column("manual_risk_level", sa.String(32), nullable=False),
        sa.Column("verification_status", sa.String(32), nullable=False),
        sa.Column("evidence_urls_json", sa.JSON(), nullable=True),
        sa.Column("manual_notes", sa.Text(), nullable=True),
        sa.Column("verified_by", sa.String(255), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["subject_id"], ["csl_subjects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("subject_id"),
    )
    for col in [
        "subject_id",
        "chinese_name",
        "unified_social_credit_code",
        "taxpayer_id",
        "registration_number",
        "manual_risk_level",
        "verification_status",
    ]:
        op.create_index(f"ix_csl_subject_manual_enrichments_{col}", "csl_subject_manual_enrichments", [col])

    op.add_column("legal_documents", sa.Column("content_status", sa.String(32), nullable=False, server_default="ready"))
    op.add_column("legal_documents", sa.Column("content_error", sa.Text(), nullable=True))
    op.add_column("legal_documents", sa.Column("content_length", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("legal_documents", sa.Column("fetched_content_url", sa.Text(), nullable=True))
    op.create_index("ix_legal_documents_content_status", "legal_documents", ["content_status"])
    op.create_index("ix_legal_documents_content_length", "legal_documents", ["content_length"])
    op.execute("UPDATE legal_documents SET content_length = length(coalesce(content_text, ''))")
    op.execute(
        "UPDATE legal_documents SET content_status = 'metadata_only', "
        "content_error = '历史归档正文为空或不可用，需要重新抓取。' "
        "WHERE length(coalesce(content_text, '')) = 0"
    )
    op.execute(
        "UPDATE legal_documents SET content_status = 'metadata_only', "
        "content_error = '历史归档抓取到访问限制页，需要重新抓取。' "
        "WHERE lower(coalesce(content_text, '')) LIKE '%aggressive automated scraping%'"
    )

    op.add_column("llm_analyses", sa.Column("target_content_hash", sa.String(64), nullable=True))
    op.add_column("llm_analyses", sa.Column("status", sa.String(32), nullable=False, server_default="success"))
    op.add_column("llm_analyses", sa.Column("is_usable", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("llm_analyses", sa.Column("error_message", sa.Text(), nullable=True))
    op.create_index("ix_llm_analyses_target_content_hash", "llm_analyses", ["target_content_hash"])
    op.create_index("ix_llm_analyses_status", "llm_analyses", ["status"])
    op.create_index("ix_llm_analyses_is_usable", "llm_analyses", ["is_usable"])
    op.execute(
        "UPDATE llm_analyses SET is_usable = 0, status = 'legacy_unusable', "
        "error_message = '历史 LLM 分析没有当前正文 hash 或不可解析，需要重跑。' "
        "WHERE parsed_json IS NULL OR importance_level = 'unknown'"
    )

    op.add_column("briefings", sa.Column("status", sa.String(32), nullable=False, server_default="success"))
    op.add_column("briefings", sa.Column("error_message", sa.Text(), nullable=True))
    op.create_index("ix_briefings_status", "briefings", ["status"])

    op.create_table(
        "app_run_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("component", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("related_table", sa.String(128), nullable=True),
        sa.Column("related_id", sa.String(36), nullable=True),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("details_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ["component", "status", "related_table", "related_id", "created_at"]:
        op.create_index(f"ix_app_run_logs_{col}", "app_run_logs", [col])


def downgrade() -> None:
    op.drop_table("app_run_logs")
    op.drop_index("ix_briefings_status", table_name="briefings")
    op.drop_column("briefings", "error_message")
    op.drop_column("briefings", "status")
    op.drop_index("ix_llm_analyses_is_usable", table_name="llm_analyses")
    op.drop_index("ix_llm_analyses_status", table_name="llm_analyses")
    op.drop_index("ix_llm_analyses_target_content_hash", table_name="llm_analyses")
    op.drop_column("llm_analyses", "error_message")
    op.drop_column("llm_analyses", "is_usable")
    op.drop_column("llm_analyses", "status")
    op.drop_column("llm_analyses", "target_content_hash")
    op.drop_index("ix_legal_documents_content_length", table_name="legal_documents")
    op.drop_index("ix_legal_documents_content_status", table_name="legal_documents")
    op.drop_column("legal_documents", "fetched_content_url")
    op.drop_column("legal_documents", "content_length")
    op.drop_column("legal_documents", "content_error")
    op.drop_column("legal_documents", "content_status")
    op.drop_table("csl_subject_manual_enrichments")
    op.drop_table("csl_subject_records")
    op.drop_table("csl_subjects")
