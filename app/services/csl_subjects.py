from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.csl import (
    CSLIdentifier,
    CSLManualEnrichment,
    CSLRecord,
    CSLSubject,
    CSLSubjectManualEnrichment,
    CSLSubjectRecord,
)
from app.services.normalization import normalize_identifier, normalize_name, stable_json_hash


WEAK_IDENTIFIER_MARKERS = (
    "directive",
    "executive order",
    "website",
    "email",
    "phone",
    "program",
    "sanction",
)

STRONG_IDENTIFIER_MARKERS = (
    "unified social credit",
    "uscc",
    "swift",
    "bic",
    "lei",
    "passport",
    "tax",
    "registration",
    "government gazette",
    "imo",
    "mmsi",
    "isin",
    "ticker",
    "duns",
    "national id",
)


def assign_subject_for_record(
    db: Session,
    record: CSLRecord,
    payload: dict[str, Any] | None = None,
) -> CSLSubject:
    candidates = build_subject_identities(record, payload)
    method, match_key, subject_key = candidates[0]
    now = datetime.now(timezone.utc)
    subject = None
    for candidate_method, candidate_match_key, candidate_subject_key in candidates:
        subject = db.execute(
            select(CSLSubject).where(CSLSubject.subject_key == candidate_subject_key)
        ).scalars().first()
        if subject is not None:
            method, match_key, subject_key = (
                candidate_method,
                candidate_match_key,
                candidate_subject_key,
            )
            break
        if candidate_method == "official_identity":
            subject = _find_subject_by_official_identity(db, record)
            if subject is not None:
                method, match_key, subject_key = (
                    candidate_method,
                    candidate_match_key,
                    subject.subject_key,
                )
                break
    if subject is None:
        subject = CSLSubject(
            subject_key=subject_key,
            primary_name=record.name,
            normalized_primary_name=record.normalized_name or normalize_name(record.name),
            subject_type=record.type or "Unknown",
            country_primary=record.country_primary,
            aggregation_method=method,
            first_seen_at=record.first_seen_at or now,
            last_seen_at=record.last_seen_at or now,
        )
        db.add(subject)
        db.flush()
    else:
        if not subject.primary_name and record.name:
            subject.primary_name = record.name
            subject.normalized_primary_name = record.normalized_name or normalize_name(record.name)
        if not subject.country_primary and record.country_primary:
            subject.country_primary = record.country_primary
        subject.last_seen_at = _later(subject.last_seen_at, record.last_seen_at or now)

    link = db.execute(
        select(CSLSubjectRecord).where(CSLSubjectRecord.record_id == record.id)
    ).scalars().first()
    if link is None:
        db.add(
            CSLSubjectRecord(
                subject_id=subject.id,
                record_id=record.id,
                match_method=method,
                match_key=match_key,
                confidence=1.0 if method != "single_record" else 0.5,
            )
        )
    elif link.subject_id != subject.id or link.match_key != match_key:
        link.subject_id = subject.id
        link.match_method = method
        link.match_key = match_key
        link.confidence = 1.0 if method != "single_record" else 0.5

    _ensure_subject_manual_enrichment(db, subject.id, record.id)
    return subject


def build_subject_identity(
    record: CSLRecord,
    payload: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    return build_subject_identities(record, payload)[0]


def build_subject_identities(
    record: CSLRecord,
    payload: dict[str, Any] | None = None,
) -> list[tuple[str, str, str]]:
    candidates: list[tuple[str, str, str]] = []
    strong_identifiers = _strong_identifiers_from_payload(payload) if payload else []
    if not strong_identifiers:
        strong_identifiers = _strong_identifiers_from_record(record)
    if strong_identifiers:
        facts = {
            "type": normalize_name(record.type or "Unknown"),
            "identifiers": sorted(strong_identifiers, key=lambda item: json.dumps(item, sort_keys=True)),
        }
        match_key = json.dumps(facts, ensure_ascii=False, sort_keys=True)
        candidates.append(
            ("strong_identifier", match_key, stable_json_hash({"method": "strong_identifier", **facts}))
        )

    normalized_name = record.normalized_name or normalize_name(record.name)
    if record.csl_id and record.entity_number and normalized_name:
        facts = {
            "csl_id": normalize_identifier(record.csl_id),
            "entity_number": normalize_identifier(record.entity_number),
            "name_signature": _name_signature(normalized_name),
            "type": normalize_name(record.type or "Unknown"),
        }
        match_key = json.dumps(facts, ensure_ascii=False, sort_keys=True)
        candidates.append(
            ("official_identity", match_key, stable_json_hash({"method": "official_identity", **facts}))
        )

    facts = {"source_record_key": record.source_record_key}
    match_key = json.dumps(facts, ensure_ascii=False, sort_keys=True)
    candidates.append(("single_record", match_key, stable_json_hash({"method": "single_record", **facts})))
    return candidates


def backfill_missing_subjects(db: Session, batch_size: int = 500) -> int:
    total = 0
    while True:
        records = (
            db.query(CSLRecord)
            .options(
                selectinload(CSLRecord.identifiers),
                selectinload(CSLRecord.manual_enrichment),
            )
            .outerjoin(CSLSubjectRecord, CSLSubjectRecord.record_id == CSLRecord.id)
            .filter(CSLSubjectRecord.id.is_(None))
            .order_by(CSLRecord.created_at)
            .limit(batch_size)
            .all()
        )
        if not records:
            break
        for record in records:
            assign_subject_for_record(db, record, record.raw_payload_json)
        db.commit()
        total += len(records)
    return total


def subject_count(db: Session) -> int:
    return db.query(func.count(CSLSubject.id)).scalar() or 0


def rebuild_all_subjects(db: Session, batch_size: int = 500) -> int:
    db.query(CSLSubjectRecord).delete()
    db.query(CSLSubjectManualEnrichment).delete()
    db.query(CSLSubject).delete()
    db.flush()
    total = 0
    offset = 0
    while True:
        records = (
            db.query(CSLRecord)
            .options(
                selectinload(CSLRecord.identifiers),
                selectinload(CSLRecord.manual_enrichment),
            )
            .order_by(CSLRecord.created_at, CSLRecord.id)
            .offset(offset)
            .limit(batch_size)
            .all()
        )
        if not records:
            break
        for record in records:
            assign_subject_for_record(db, record, record.raw_payload_json)
        db.commit()
        total += len(records)
        offset += batch_size
    return total


def _ensure_subject_manual_enrichment(db: Session, subject_id: str, record_id: str) -> None:
    existing = db.execute(
        select(CSLSubjectManualEnrichment).where(
            CSLSubjectManualEnrichment.subject_id == subject_id
        )
    ).scalars().first()
    if existing is None:
        existing = CSLSubjectManualEnrichment(subject_id=subject_id)
        db.add(existing)
        db.flush()

    record_manual = db.execute(
        select(CSLManualEnrichment).where(CSLManualEnrichment.record_id == record_id)
    ).scalars().first()
    if not record_manual:
        return
    for field in (
        "chinese_name",
        "unified_social_credit_code",
        "taxpayer_id",
        "registration_number",
        "legal_representative",
        "business_scope",
        "parent_company",
        "manual_notes",
        "verified_by",
    ):
        if not getattr(existing, field) and getattr(record_manual, field):
            setattr(existing, field, getattr(record_manual, field))
    if existing.manual_risk_level == "unknown" and record_manual.manual_risk_level != "unknown":
        existing.manual_risk_level = record_manual.manual_risk_level
    if existing.verification_status == "pending" and record_manual.verification_status != "pending":
        existing.verification_status = record_manual.verification_status
    if not existing.evidence_urls_json and record_manual.evidence_urls_json:
        existing.evidence_urls_json = record_manual.evidence_urls_json


def _find_subject_by_official_identity(db: Session, record: CSLRecord) -> CSLSubject | None:
    normalized_name = record.normalized_name or normalize_name(record.name)
    if not record.csl_id or not record.entity_number or not normalized_name:
        return None
    expected_signature = _name_signature(normalized_name)
    rows = (
        db.query(CSLSubject, CSLRecord.normalized_name)
        .join(CSLSubjectRecord, CSLSubjectRecord.subject_id == CSLSubject.id)
        .join(CSLRecord, CSLRecord.id == CSLSubjectRecord.record_id)
        .filter(CSLRecord.id != record.id)
        .filter(CSLRecord.csl_id == record.csl_id)
        .filter(CSLRecord.entity_number == record.entity_number)
        .filter(CSLRecord.type == record.type)
        .order_by(CSLSubject.created_at)
        .all()
    )
    for subject, existing_name in rows:
        if _name_signature(existing_name or "") == expected_signature:
            return subject
    return None


def _strong_identifiers_from_record(record: CSLRecord) -> list[dict[str, str]]:
    return _strong_identifiers(
        {
            "id_type": item.id_type,
            "id_value": item.id_value,
            "country": item.country,
        }
        for item in (record.identifiers or [])
    )


def _strong_identifiers_from_payload(payload: dict[str, Any] | None) -> list[dict[str, str]]:
    if not payload:
        return []
    raw_ids = payload.get("ids")
    items = raw_ids if isinstance(raw_ids, list) else ([raw_ids] if raw_ids else [])
    normalized: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            normalized.append({"id_type": "unknown", "id_value": item, "country": None})
            continue
        if not isinstance(item, dict):
            continue
        raw_value = _first_present(item, ["id", "number", "value", "id_value", "identifier"])
        normalized.append(
            {
                "id_type": _first_present(item, ["type", "id_type", "identifier_type", "name"]),
                "id_value": raw_value,
                "country": _first_present(item, ["country", "country_name"]),
            }
        )
    return _strong_identifiers(normalized)


def _strong_identifiers(items) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in items:
        id_type = str(item.get("id_type") or "unknown").strip()
        id_value = normalize_identifier(item.get("id_value"))
        country = normalize_identifier(item.get("country"))
        normalized_type = normalize_name(id_type)
        if not id_value or not _is_strong_identifier_type(normalized_type):
            continue
        key = (normalized_type, id_value, country)
        if key in seen:
            continue
        seen.add(key)
        result.append({"type": normalized_type, "value": id_value, "country": country})
    return result


def _is_strong_identifier_type(normalized_type: str) -> bool:
    if any(marker in normalized_type for marker in WEAK_IDENTIFIER_MARKERS):
        return False
    return any(marker in normalized_type for marker in STRONG_IDENTIFIER_MARKERS)


def _first_present(data: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return None


def _later(left: datetime | None, right: datetime | None) -> datetime:
    if left is None:
        return right or datetime.now(timezone.utc)
    if right is None:
        return left
    comparable_left = left if left.tzinfo else left.replace(tzinfo=timezone.utc)
    comparable_right = right if right.tzinfo else right.replace(tzinfo=timezone.utc)
    return left if comparable_left >= comparable_right else right


def _name_signature(normalized_name: str) -> str:
    tokens = [token for token in normalized_name.split() if token]
    return " ".join(sorted(tokens)) or normalized_name
