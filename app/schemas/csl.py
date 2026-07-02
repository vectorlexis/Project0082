from typing import Any

from pydantic import BaseModel, Field


class ManualEnrichmentIn(BaseModel):
    chinese_name: str | None = None
    unified_social_credit_code: str | None = None
    taxpayer_id: str | None = None
    registration_number: str | None = None
    legal_representative: str | None = None
    business_scope: str | None = None
    parent_company: str | None = None
    manual_risk_level: str = "unknown"
    verification_status: str = "pending"
    evidence_urls_json: list[str] | None = None
    manual_notes: str | None = None
    verified_by: str | None = None


class ImportResultOut(BaseModel):
    batch_id: str
    status: str
    total_records: int
    inserted_records: int
    updated_records: int
    unchanged_records: int
    failed_records: int
    error_message: str | None = None
    duplicate_of_batch_id: str | None = None


class RecordListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int

