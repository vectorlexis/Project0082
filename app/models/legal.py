from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import utcnow, uuid_str


class LegalSource(Base):
    __tablename__ = "legal_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    collection: Mapped[str] = mapped_column(String(32), default="regulatory", index=True)
    jurisdiction: Mapped[str] = mapped_column(String(32), index=True)
    authority: Mapped[str] = mapped_column(String(128), index=True)
    name: Mapped[str] = mapped_column(String(500))
    source_type: Mapped[str] = mapped_column(String(32), index=True)
    base_url: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    fetch_interval_minutes: Mapped[int] = mapped_column(default=1440)
    parser_name: Mapped[str] = mapped_column(String(128), index=True)
    keywords_json: Mapped[list[str] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    fetch_runs: Mapped[list["LegalFetchRun"]] = relationship(back_populates="source")
    documents: Mapped[list["LegalDocument"]] = relationship(back_populates="source")


class LegalFetchRun(Base):
    __tablename__ = "legal_fetch_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("legal_sources.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="success", index=True)
    items_seen: Mapped[int] = mapped_column(default=0)
    items_added: Mapped[int] = mapped_column(default=0)
    items_updated: Mapped[int] = mapped_column(default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    source: Mapped[LegalSource] = relationship(back_populates="fetch_runs")


class LegalDocument(Base):
    __tablename__ = "legal_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("legal_sources.id", ondelete="CASCADE"), index=True
    )
    collection: Mapped[str] = mapped_column(String(32), default="regulatory", index=True)
    jurisdiction: Mapped[str] = mapped_column(String(32), index=True)
    authority: Mapped[str] = mapped_column(String(128), index=True)
    document_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(1000), index=True)
    document_type: Mapped[str] = mapped_column(String(64), default="unknown", index=True)
    official_url: Mapped[str | None] = mapped_column(Text)
    html_url: Mapped[str | None] = mapped_column(Text)
    pdf_url: Mapped[str | None] = mapped_column(Text)
    xml_url: Mapped[str | None] = mapped_column(Text)
    published_date: Mapped[str | None] = mapped_column(String(64), index=True)
    published_date_iso: Mapped[str | None] = mapped_column(String(32), index=True)
    effective_date: Mapped[str | None] = mapped_column(String(64))
    agency_names_text: Mapped[str | None] = mapped_column(Text)
    abstract: Mapped[str | None] = mapped_column(Text)
    source_tags_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    normalized_tags_json: Mapped[list[str] | None] = mapped_column(JSON)
    raw_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    raw_file_path: Mapped[str | None] = mapped_column(Text)
    markdown_path: Mapped[str | None] = mapped_column(Text)
    content_text: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    content_status: Mapped[str] = mapped_column(String(32), default="ready", index=True)
    content_error: Mapped[str | None] = mapped_column(Text)
    content_length: Mapped[int] = mapped_column(Integer, default=0, index=True)
    fetched_content_url: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    source: Mapped[LegalSource] = relationship(back_populates="documents")
    versions: Mapped[list["LegalDocumentVersion"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="LegalDocumentVersion.version_no"
    )
    interest_matches: Mapped[list["RegulatoryInterestMatch"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class LegalDocumentVersion(Base):
    __tablename__ = "legal_document_versions"
    __table_args__ = (Index("ix_legal_doc_versions_doc_version", "document_id", "version_no"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("legal_documents.id", ondelete="CASCADE"), index=True
    )
    version_no: Mapped[int] = mapped_column(default=1)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    raw_file_path: Mapped[str | None] = mapped_column(Text)
    markdown_path: Mapped[str | None] = mapped_column(Text)
    diff_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[LegalDocument] = relationship(back_populates="versions")


class RegulatoryInterest(Base):
    __tablename__ = "regulatory_interests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    name: Mapped[str] = mapped_column(String(255), index=True)
    description: Mapped[str] = mapped_column(Text)
    include_examples_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    exclude_examples_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    priority: Mapped[str] = mapped_column(String(32), default="medium", index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    match_threshold: Mapped[float] = mapped_column(Float, default=0.75)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    matches: Mapped[list["RegulatoryInterestMatch"]] = relationship(
        back_populates="interest", cascade="all, delete-orphan"
    )


class RegulatoryInterestMatch(Base):
    __tablename__ = "regulatory_interest_matches"
    __table_args__ = (
        UniqueConstraint("document_id", "interest_id", name="uq_reg_interest_match_doc_interest"),
        Index("ix_reg_interest_match_doc_interest", "document_id", "interest_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("legal_documents.id", ondelete="CASCADE"), index=True
    )
    interest_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("regulatory_interests.id", ondelete="CASCADE"), index=True
    )
    is_match: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    relation: Mapped[str] = mapped_column(String(32), default="none", index=True)
    importance: Mapped[str] = mapped_column(String(32), default="low", index=True)
    include_in_briefing: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(64), default="unknown")
    model: Mapped[str] = mapped_column(String(255), default="unknown")
    prompt_version: Mapped[str] = mapped_column(String(64), default="regulatory_interest_v1")
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    target_content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="success", index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    raw_output: Mapped[str | None] = mapped_column(Text)
    parsed_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    document: Mapped[LegalDocument] = relationship(back_populates="interest_matches")
    interest: Mapped[RegulatoryInterest] = relationship(back_populates="matches")
