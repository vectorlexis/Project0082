"""initial schema

Revision ID: 20260616_0001
Revises:
Create Date: 2026-06-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260616_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "csl_import_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("original_filename", sa.String(500), nullable=False),
        sa.Column("stored_file_path", sa.Text(), nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("total_records", sa.Integer(), nullable=False),
        sa.Column("inserted_records", sa.Integer(), nullable=False),
        sa.Column("updated_records", sa.Integer(), nullable=False),
        sa.Column("unchanged_records", sa.Integer(), nullable=False),
        sa.Column("failed_records", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.create_index("ix_csl_import_batches_file_sha256", "csl_import_batches", ["file_sha256"])
    op.create_index("ix_csl_import_batches_status", "csl_import_batches", ["status"])
    op.create_index("ix_csl_import_batches_uploaded_at", "csl_import_batches", ["uploaded_at"])

    op.create_table(
        "change_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(32), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("related_table", sa.String(128), nullable=True),
        sa.Column("related_id", sa.String(36), nullable=True),
        sa.Column("source", sa.String(255), nullable=True),
        sa.Column("event_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
    )
    for col in ["event_type", "severity", "related_table", "related_id", "source", "event_date", "created_at"]:
        op.create_index(f"ix_change_events_{col}", "change_events", [col])
    op.create_index("ix_change_events_type_created", "change_events", ["event_type", "created_at"])

    op.create_table(
        "csl_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_record_key", sa.String(64), nullable=False, unique=True),
        sa.Column("csl_id", sa.String(255), nullable=True),
        sa.Column("entity_number", sa.String(255), nullable=True),
        sa.Column("source", sa.String(255), nullable=True),
        sa.Column("source_list_url", sa.Text(), nullable=True),
        sa.Column("source_information_url", sa.Text(), nullable=True),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("name", sa.String(1000), nullable=True),
        sa.Column("normalized_name", sa.String(1000), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("programs_text", sa.Text(), nullable=True),
        sa.Column("license_requirement", sa.Text(), nullable=True),
        sa.Column("license_policy", sa.Text(), nullable=True),
        sa.Column("federal_register_notice", sa.Text(), nullable=True),
        sa.Column("start_date", sa.String(64), nullable=True),
        sa.Column("end_date", sa.String(64), nullable=True),
        sa.Column("country_primary", sa.String(255), nullable=True),
        sa.Column("raw_payload_json", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_import_batch_id", sa.String(36), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["last_import_batch_id"], ["csl_import_batches.id"], ondelete="SET NULL"),
    )
    for col in [
        "source_record_key",
        "csl_id",
        "entity_number",
        "source",
        "type",
        "name",
        "normalized_name",
        "country_primary",
        "payload_hash",
        "last_seen_at",
        "last_import_batch_id",
        "is_active",
    ]:
        op.create_index(f"ix_csl_records_{col}", "csl_records", [col])

    op.create_table(
        "csl_names",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(1000), nullable=False),
        sa.Column("normalized_name", sa.String(1000), nullable=False),
        sa.Column("name_type", sa.String(64), nullable=False),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("is_official", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["csl_records.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("record_id", "normalized_name", "name_type", name="uq_csl_name_record_norm_type"),
    )
    for col in ["record_id", "normalized_name", "name_type", "language"]:
        op.create_index(f"ix_csl_names_{col}", "csl_names", [col])

    op.create_table(
        "csl_addresses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_id", sa.String(36), nullable=False),
        sa.Column("raw_address", sa.Text(), nullable=True),
        sa.Column("city", sa.String(255), nullable=True),
        sa.Column("state", sa.String(255), nullable=True),
        sa.Column("postal_code", sa.String(128), nullable=True),
        sa.Column("country", sa.String(255), nullable=True),
        sa.Column("normalized_address", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["csl_records.id"], ondelete="CASCADE"),
    )
    for col in ["record_id", "city", "country"]:
        op.create_index(f"ix_csl_addresses_{col}", "csl_addresses", [col])

    op.create_table(
        "csl_identifiers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_id", sa.String(36), nullable=False),
        sa.Column("id_type", sa.String(255), nullable=True),
        sa.Column("id_value", sa.String(1000), nullable=True),
        sa.Column("country", sa.String(255), nullable=True),
        sa.Column("issue_date", sa.String(64), nullable=True),
        sa.Column("expiration_date", sa.String(64), nullable=True),
        sa.Column("is_official", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["csl_records.id"], ondelete="CASCADE"),
    )
    for col in ["record_id", "id_type", "id_value", "country"]:
        op.create_index(f"ix_csl_identifiers_{col}", "csl_identifiers", [col])
    op.create_index("ix_csl_identifiers_type_value", "csl_identifiers", ["id_type", "id_value"])

    op.create_table(
        "csl_programs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_id", sa.String(36), nullable=False),
        sa.Column("program_code", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["csl_records.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("record_id", "program_code", name="uq_csl_program_record_code"),
    )
    for col in ["record_id", "program_code"]:
        op.create_index(f"ix_csl_programs_{col}", "csl_programs", [col])

    op.create_table(
        "csl_manual_enrichments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("record_id", sa.String(36), nullable=False, unique=True),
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
        sa.ForeignKeyConstraint(["record_id"], ["csl_records.id"], ondelete="CASCADE"),
    )
    for col in ["record_id", "chinese_name", "unified_social_credit_code", "taxpayer_id", "registration_number", "manual_risk_level", "verification_status"]:
        op.create_index(f"ix_csl_manual_enrichments_{col}", "csl_manual_enrichments", [col])

    op.create_table(
        "legal_sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("jurisdiction", sa.String(32), nullable=False),
        sa.Column("authority", sa.String(128), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("fetch_interval_minutes", sa.Integer(), nullable=False),
        sa.Column("parser_name", sa.String(128), nullable=False),
        sa.Column("keywords_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ["jurisdiction", "authority", "source_type", "enabled", "parser_name"]:
        op.create_index(f"ix_legal_sources_{col}", "legal_sources", [col])

    op.create_table(
        "legal_fetch_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("items_seen", sa.Integer(), nullable=False),
        sa.Column("items_added", sa.Integer(), nullable=False),
        sa.Column("items_updated", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["source_id"], ["legal_sources.id"], ondelete="CASCADE"),
    )
    for col in ["source_id", "status"]:
        op.create_index(f"ix_legal_fetch_runs_{col}", "legal_fetch_runs", [col])

    op.create_table(
        "legal_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), nullable=False),
        sa.Column("jurisdiction", sa.String(32), nullable=False),
        sa.Column("authority", sa.String(128), nullable=False),
        sa.Column("document_key", sa.String(64), nullable=False, unique=True),
        sa.Column("title", sa.String(1000), nullable=False),
        sa.Column("document_type", sa.String(64), nullable=False),
        sa.Column("official_url", sa.Text(), nullable=True),
        sa.Column("html_url", sa.Text(), nullable=True),
        sa.Column("pdf_url", sa.Text(), nullable=True),
        sa.Column("xml_url", sa.Text(), nullable=True),
        sa.Column("published_date", sa.String(64), nullable=True),
        sa.Column("effective_date", sa.String(64), nullable=True),
        sa.Column("agency_names_text", sa.Text(), nullable=True),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("raw_metadata_json", sa.JSON(), nullable=True),
        sa.Column("raw_file_path", sa.Text(), nullable=True),
        sa.Column("markdown_path", sa.Text(), nullable=True),
        sa.Column("content_text", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["legal_sources.id"], ondelete="CASCADE"),
    )
    for col in ["source_id", "jurisdiction", "authority", "document_key", "title", "document_type", "published_date", "content_hash", "last_seen_at"]:
        op.create_index(f"ix_legal_documents_{col}", "legal_documents", [col])

    op.create_table(
        "legal_document_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("raw_file_path", sa.Text(), nullable=True),
        sa.Column("markdown_path", sa.Text(), nullable=True),
        sa.Column("diff_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["legal_documents.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_legal_document_versions_document_id", "legal_document_versions", ["document_id"])
    op.create_index("ix_legal_document_versions_content_hash", "legal_document_versions", ["content_hash"])
    op.create_index("ix_legal_doc_versions_doc_version", "legal_document_versions", ["document_id", "version_no"])

    op.create_table(
        "llm_analyses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("target_type", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(255), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("raw_output", sa.Text(), nullable=True),
        sa.Column("parsed_json", sa.JSON(), nullable=True),
        sa.Column("summary_cn", sa.Text(), nullable=True),
        sa.Column("importance_level", sa.String(32), nullable=False),
        sa.Column("importance_score", sa.Float(), nullable=True),
        sa.Column("reason_cn", sa.Text(), nullable=True),
        sa.Column("recommended_action_cn", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ["target_type", "target_id", "input_hash", "importance_level", "created_at"]:
        op.create_index(f"ix_llm_analyses_{col}", "llm_analyses", [col])
    op.create_index("ix_llm_target", "llm_analyses", ["target_type", "target_id"])

    op.create_table(
        "briefings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("briefing_type", sa.String(64), nullable=False),
        sa.Column("title", sa.String(1000), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("markdown_path", sa.Text(), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("related_events_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ["briefing_type", "date", "created_at"]:
        op.create_index(f"ix_briefings_{col}", "briefings", [col])


def downgrade() -> None:
    for table in [
        "briefings",
        "llm_analyses",
        "legal_document_versions",
        "legal_documents",
        "legal_fetch_runs",
        "legal_sources",
        "csl_manual_enrichments",
        "csl_programs",
        "csl_identifiers",
        "csl_addresses",
        "csl_names",
        "csl_records",
        "change_events",
        "csl_import_batches",
    ]:
        op.drop_table(table)

