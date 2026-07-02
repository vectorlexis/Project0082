from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import utcnow, uuid_str


class CSLImportBatch(Base):
    __tablename__ = "csl_import_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    original_filename: Mapped[str] = mapped_column(String(500))
    stored_file_path: Mapped[str] = mapped_column(Text)
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    total_records: Mapped[int] = mapped_column(default=0)
    inserted_records: Mapped[int] = mapped_column(default=0)
    updated_records: Mapped[int] = mapped_column(default=0)
    unchanged_records: Mapped[int] = mapped_column(default=0)
    failed_records: Mapped[int] = mapped_column(default=0)
    error_message: Mapped[str | None] = mapped_column(Text)


class CSLRecord(Base):
    __tablename__ = "csl_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    source_record_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csl_id: Mapped[str | None] = mapped_column(String(255), index=True)
    entity_number: Mapped[str | None] = mapped_column(String(255), index=True)
    source: Mapped[str | None] = mapped_column(String(255), index=True)
    source_list_url: Mapped[str | None] = mapped_column(Text)
    source_information_url: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(64), default="Unknown", index=True)
    name: Mapped[str | None] = mapped_column(String(1000), index=True)
    normalized_name: Mapped[str | None] = mapped_column(String(1000), index=True)
    remarks: Mapped[str | None] = mapped_column(Text)
    programs_text: Mapped[str | None] = mapped_column(Text)
    license_requirement: Mapped[str | None] = mapped_column(Text)
    license_policy: Mapped[str | None] = mapped_column(Text)
    federal_register_notice: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[str | None] = mapped_column(String(64))
    end_date: Mapped[str | None] = mapped_column(String(64))
    country_primary: Mapped[str | None] = mapped_column(String(255), index=True)
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(String(64), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    last_import_batch_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("csl_import_batches.id", ondelete="SET NULL"), index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    names: Mapped[list["CSLName"]] = relationship(
        back_populates="record", cascade="all, delete-orphan"
    )
    addresses: Mapped[list["CSLAddress"]] = relationship(
        back_populates="record", cascade="all, delete-orphan"
    )
    identifiers: Mapped[list["CSLIdentifier"]] = relationship(
        back_populates="record", cascade="all, delete-orphan"
    )
    programs: Mapped[list["CSLProgram"]] = relationship(
        back_populates="record", cascade="all, delete-orphan"
    )
    manual_enrichment: Mapped["CSLManualEnrichment | None"] = relationship(
        back_populates="record", cascade="all, delete-orphan", uselist=False
    )
    subject_link: Mapped["CSLSubjectRecord | None"] = relationship(
        back_populates="record", cascade="all, delete-orphan", uselist=False
    )


class CSLSubject(Base):
    __tablename__ = "csl_subjects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    subject_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    primary_name: Mapped[str | None] = mapped_column(String(1000), index=True)
    normalized_primary_name: Mapped[str | None] = mapped_column(String(1000), index=True)
    subject_type: Mapped[str] = mapped_column(String(64), default="Unknown", index=True)
    country_primary: Mapped[str | None] = mapped_column(String(255), index=True)
    aggregation_method: Mapped[str] = mapped_column(String(64), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    record_links: Mapped[list["CSLSubjectRecord"]] = relationship(
        back_populates="subject", cascade="all, delete-orphan"
    )
    manual_enrichment: Mapped["CSLSubjectManualEnrichment | None"] = relationship(
        back_populates="subject", cascade="all, delete-orphan", uselist=False
    )


class CSLSubjectRecord(Base):
    __tablename__ = "csl_subject_records"
    __table_args__ = (
        UniqueConstraint("record_id", name="uq_csl_subject_record_record"),
        UniqueConstraint("subject_id", "record_id", name="uq_csl_subject_record_subject_record"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    subject_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_subjects.id", ondelete="CASCADE"), index=True
    )
    record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_records.id", ondelete="CASCADE"), index=True
    )
    match_method: Mapped[str] = mapped_column(String(64), index=True)
    match_key: Mapped[str] = mapped_column(String(1000), index=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    subject: Mapped[CSLSubject] = relationship(back_populates="record_links")
    record: Mapped[CSLRecord] = relationship(back_populates="subject_link")


class CSLName(Base):
    __tablename__ = "csl_names"
    __table_args__ = (
        UniqueConstraint("record_id", "normalized_name", "name_type", name="uq_csl_name_record_norm_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_records.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(1000))
    normalized_name: Mapped[str] = mapped_column(String(1000), index=True)
    name_type: Mapped[str] = mapped_column(String(64), default="unknown", index=True)
    language: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    is_official: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[CSLRecord] = relationship(back_populates="names")


class CSLAddress(Base):
    __tablename__ = "csl_addresses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_records.id", ondelete="CASCADE"), index=True
    )
    raw_address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(255), index=True)
    state: Mapped[str | None] = mapped_column(String(255))
    postal_code: Mapped[str | None] = mapped_column(String(128))
    country: Mapped[str | None] = mapped_column(String(255), index=True)
    normalized_address: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[CSLRecord] = relationship(back_populates="addresses")


class CSLIdentifier(Base):
    __tablename__ = "csl_identifiers"
    __table_args__ = (
        Index("ix_csl_identifiers_type_value", "id_type", "id_value"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_records.id", ondelete="CASCADE"), index=True
    )
    id_type: Mapped[str | None] = mapped_column(String(255), index=True)
    id_value: Mapped[str | None] = mapped_column(String(1000), index=True)
    country: Mapped[str | None] = mapped_column(String(255), index=True)
    issue_date: Mapped[str | None] = mapped_column(String(64))
    expiration_date: Mapped[str | None] = mapped_column(String(64))
    is_official: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[CSLRecord] = relationship(back_populates="identifiers")


class CSLProgram(Base):
    __tablename__ = "csl_programs"
    __table_args__ = (
        UniqueConstraint("record_id", "program_code", name="uq_csl_program_record_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_records.id", ondelete="CASCADE"), index=True
    )
    program_code: Mapped[str] = mapped_column(String(255), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[CSLRecord] = relationship(back_populates="programs")


class CSLManualEnrichment(Base):
    __tablename__ = "csl_manual_enrichments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_records.id", ondelete="CASCADE"), unique=True, index=True
    )
    chinese_name: Mapped[str | None] = mapped_column(String(1000), index=True)
    unified_social_credit_code: Mapped[str | None] = mapped_column(String(255), index=True)
    taxpayer_id: Mapped[str | None] = mapped_column(String(255), index=True)
    registration_number: Mapped[str | None] = mapped_column(String(255), index=True)
    legal_representative: Mapped[str | None] = mapped_column(String(500))
    business_scope: Mapped[str | None] = mapped_column(Text)
    parent_company: Mapped[str | None] = mapped_column(String(1000))
    manual_risk_level: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    verification_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    evidence_urls_json: Mapped[list[str] | None] = mapped_column(JSON)
    manual_notes: Mapped[str | None] = mapped_column(Text)
    verified_by: Mapped[str | None] = mapped_column(String(255))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    record: Mapped[CSLRecord] = relationship(back_populates="manual_enrichment")


class CSLSubjectManualEnrichment(Base):
    __tablename__ = "csl_subject_manual_enrichments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    subject_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("csl_subjects.id", ondelete="CASCADE"), unique=True, index=True
    )
    chinese_name: Mapped[str | None] = mapped_column(String(1000), index=True)
    unified_social_credit_code: Mapped[str | None] = mapped_column(String(255), index=True)
    taxpayer_id: Mapped[str | None] = mapped_column(String(255), index=True)
    registration_number: Mapped[str | None] = mapped_column(String(255), index=True)
    legal_representative: Mapped[str | None] = mapped_column(String(500))
    business_scope: Mapped[str | None] = mapped_column(Text)
    parent_company: Mapped[str | None] = mapped_column(String(1000))
    manual_risk_level: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    verification_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    evidence_urls_json: Mapped[list[str] | None] = mapped_column(JSON)
    manual_notes: Mapped[str | None] = mapped_column(Text)
    verified_by: Mapped[str | None] = mapped_column(String(255))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    subject: Mapped[CSLSubject] = relationship(back_populates="manual_enrichment")
