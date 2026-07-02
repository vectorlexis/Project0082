from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, selectinload

from app.models.csl import (
    CSLIdentifier,
    CSLManualEnrichment,
    CSLName,
    CSLProgram,
    CSLRecord,
    CSLAddress,
    CSLSubject,
    CSLSubjectManualEnrichment,
    CSLSubjectRecord,
)
from app.services.normalization import normalize_address, normalize_identifier, normalize_name
from app.services.csl_taxonomy import (
    compact_unique_displays,
    country_display,
    country_filter_clause,
    jurisdiction_filter_clause,
    risk_level_label,
    source_code,
    source_display,
    source_filter_clause,
    source_jurisdiction,
    subject_type_display,
    verification_status_label,
)


def search_csl_records(
    db: Session,
    q: str | None = None,
    source: str | None = None,
    program: str | None = None,
    country: str | None = None,
    type: str | None = None,
    identifier: str | None = None,
    license_requirement: str | None = None,
    license_policy: str | None = None,
    federal_register_notice: str | None = None,
    verification_status: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    query = db.query(CSLRecord).outerjoin(CSLName).outerjoin(CSLManualEnrichment)

    if q:
        norm_q = normalize_name(q)
        like_q = f"%{q.strip()}%"
        like_norm = f"%{norm_q}%"
        query = query.filter(
            or_(
                CSLRecord.name.ilike(like_q),
                CSLRecord.normalized_name.ilike(like_norm),
                CSLName.normalized_name.ilike(like_norm),
                CSLManualEnrichment.chinese_name.ilike(like_q),
            )
        )
    if source:
        query = query.filter(source_filter_clause(source))
    if country:
        country_clause = country_filter_clause(country)
        if country_clause is not None:
            query = query.filter(country_clause)
    if type:
        query = query.filter(CSLRecord.type == type)
    if license_requirement:
        query = query.filter(CSLRecord.license_requirement.ilike(f"%{license_requirement.strip()}%"))
    if license_policy:
        query = query.filter(CSLRecord.license_policy.ilike(f"%{license_policy.strip()}%"))
    if federal_register_notice:
        query = query.filter(
            CSLRecord.federal_register_notice.ilike(f"%{federal_register_notice.strip()}%")
        )
    if verification_status:
        query = query.filter(CSLManualEnrichment.verification_status == verification_status)
    if program:
        query = query.join(CSLProgram, CSLProgram.record_id == CSLRecord.id).filter(
            CSLProgram.program_code.ilike(f"%{program.strip()}%")
        )
    if identifier:
        norm_identifier = normalize_identifier(identifier)
        query = query.join(CSLIdentifier, CSLIdentifier.record_id == CSLRecord.id).filter(
            CSLIdentifier.id_value.ilike(f"%{norm_identifier}%")
        )

    query = query.distinct()
    total = query.count()
    records = (
        query.order_by(CSLRecord.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [record_to_list_item(record) for record in records],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


def search_csl_subjects(
    db: Session,
    q: str | None = None,
    name: str | None = None,
    address: str | None = None,
    source: str | None = None,
    jurisdiction: str | None = None,
    program: str | None = None,
    country: str | None = None,
    type: str | None = None,
    identifier: str | None = None,
    csl_id: str | None = None,
    entity_number: str | None = None,
    license_requirement: str | None = None,
    license_policy: str | None = None,
    federal_register_notice: str | None = None,
    remarks: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    chinese_name: str | None = None,
    unified_social_credit_code: str | None = None,
    taxpayer_id: str | None = None,
    registration_number: str | None = None,
    legal_representative: str | None = None,
    parent_company: str | None = None,
    verification_status: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    query = (
        db.query(CSLSubject)
        .outerjoin(CSLSubjectRecord, CSLSubjectRecord.subject_id == CSLSubject.id)
        .outerjoin(CSLRecord, CSLRecord.id == CSLSubjectRecord.record_id)
        .outerjoin(CSLName, CSLName.record_id == CSLRecord.id)
        .outerjoin(CSLIdentifier, CSLIdentifier.record_id == CSLRecord.id)
        .outerjoin(CSLAddress, CSLAddress.record_id == CSLRecord.id)
        .outerjoin(CSLProgram, CSLProgram.record_id == CSLRecord.id)
        .outerjoin(CSLManualEnrichment, CSLManualEnrichment.record_id == CSLRecord.id)
        .outerjoin(CSLSubjectManualEnrichment, CSLSubjectManualEnrichment.subject_id == CSLSubject.id)
        .options(
            selectinload(CSLSubject.manual_enrichment),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.names),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.programs),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.identifiers),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.addresses),
        )
    )

    if q:
        stripped = q.strip()
        norm_q = normalize_name(stripped)
        norm_identifier = normalize_identifier(stripped)
        like_q = f"%{stripped}%"
        like_norm = f"%{norm_q}%"
        like_identifier = f"%{norm_identifier}%"
        query = query.filter(
            or_(
                CSLSubject.primary_name.ilike(like_q),
                CSLSubject.normalized_primary_name.ilike(like_norm),
                CSLRecord.name.ilike(like_q),
                CSLRecord.normalized_name.ilike(like_norm),
                CSLRecord.csl_id.ilike(like_q),
                CSLRecord.entity_number.ilike(like_q),
                CSLRecord.source.ilike(like_q),
                CSLRecord.remarks.ilike(like_q),
                CSLRecord.programs_text.ilike(like_q),
                CSLRecord.license_requirement.ilike(like_q),
                CSLRecord.license_policy.ilike(like_q),
                CSLRecord.federal_register_notice.ilike(like_q),
                CSLName.name.ilike(like_q),
                CSLName.normalized_name.ilike(like_norm),
                CSLIdentifier.id_value.ilike(like_identifier),
                CSLIdentifier.id_type.ilike(like_q),
                CSLAddress.raw_address.ilike(like_q),
                CSLAddress.normalized_address.ilike(like_norm),
                CSLAddress.city.ilike(like_q),
                CSLAddress.state.ilike(like_q),
                CSLAddress.postal_code.ilike(like_q),
                CSLAddress.country.ilike(like_q),
                CSLManualEnrichment.chinese_name.ilike(like_q),
                CSLManualEnrichment.unified_social_credit_code.ilike(like_identifier),
                CSLManualEnrichment.taxpayer_id.ilike(like_identifier),
                CSLManualEnrichment.registration_number.ilike(like_identifier),
                CSLSubjectManualEnrichment.chinese_name.ilike(like_q),
                CSLSubjectManualEnrichment.unified_social_credit_code.ilike(like_identifier),
                CSLSubjectManualEnrichment.taxpayer_id.ilike(like_identifier),
                CSLSubjectManualEnrichment.registration_number.ilike(like_identifier),
            )
        )
    if name:
        stripped = name.strip()
        norm_name = normalize_name(stripped)
        query = query.filter(
            or_(
                CSLSubject.primary_name.ilike(f"%{stripped}%"),
                CSLSubject.normalized_primary_name.ilike(f"%{norm_name}%"),
                CSLRecord.name.ilike(f"%{stripped}%"),
                CSLRecord.normalized_name.ilike(f"%{norm_name}%"),
                CSLName.name.ilike(f"%{stripped}%"),
                CSLName.normalized_name.ilike(f"%{norm_name}%"),
            )
        )
    if address:
        stripped = address.strip()
        norm_address = normalize_address(stripped)
        query = query.filter(
            or_(
                CSLAddress.raw_address.ilike(f"%{stripped}%"),
                CSLAddress.normalized_address.ilike(f"%{norm_address}%"),
                CSLAddress.city.ilike(f"%{stripped}%"),
                CSLAddress.state.ilike(f"%{stripped}%"),
                CSLAddress.postal_code.ilike(f"%{stripped}%"),
                CSLAddress.country.ilike(f"%{stripped}%"),
            )
        )
    if source:
        query = query.filter(source_filter_clause(source))
    if jurisdiction:
        jurisdiction_clause = jurisdiction_filter_clause(jurisdiction)
        if jurisdiction_clause is not None:
            query = query.filter(jurisdiction_clause)
    if country:
        country_clause = country_filter_clause(country)
        if country_clause is not None:
            query = query.filter(country_clause)
    if type:
        query = query.filter(CSLSubject.subject_type.ilike(f"%{type.strip()}%"))
    if csl_id:
        query = query.filter(CSLRecord.csl_id.ilike(f"%{csl_id.strip()}%"))
    if entity_number:
        query = query.filter(CSLRecord.entity_number.ilike(f"%{entity_number.strip()}%"))
    if license_requirement:
        query = query.filter(CSLRecord.license_requirement.ilike(f"%{license_requirement.strip()}%"))
    if license_policy:
        query = query.filter(CSLRecord.license_policy.ilike(f"%{license_policy.strip()}%"))
    if federal_register_notice:
        query = query.filter(
            CSLRecord.federal_register_notice.ilike(f"%{federal_register_notice.strip()}%")
        )
    if remarks:
        query = query.filter(CSLRecord.remarks.ilike(f"%{remarks.strip()}%"))
    if start_date:
        query = query.filter(CSLRecord.start_date.ilike(f"%{start_date.strip()}%"))
    if end_date:
        query = query.filter(CSLRecord.end_date.ilike(f"%{end_date.strip()}%"))
    if chinese_name:
        query = query.filter(
            or_(
                CSLSubjectManualEnrichment.chinese_name.ilike(f"%{chinese_name.strip()}%"),
                CSLManualEnrichment.chinese_name.ilike(f"%{chinese_name.strip()}%"),
            )
        )
    if unified_social_credit_code:
        value = normalize_identifier(unified_social_credit_code)
        query = query.filter(
            or_(
                CSLSubjectManualEnrichment.unified_social_credit_code.ilike(f"%{value}%"),
                CSLManualEnrichment.unified_social_credit_code.ilike(f"%{value}%"),
                CSLIdentifier.id_value.ilike(f"%{value}%"),
            )
        )
    if taxpayer_id:
        value = normalize_identifier(taxpayer_id)
        query = query.filter(
            or_(
                CSLSubjectManualEnrichment.taxpayer_id.ilike(f"%{value}%"),
                CSLManualEnrichment.taxpayer_id.ilike(f"%{value}%"),
                CSLIdentifier.id_value.ilike(f"%{value}%"),
            )
        )
    if registration_number:
        value = normalize_identifier(registration_number)
        query = query.filter(
            or_(
                CSLSubjectManualEnrichment.registration_number.ilike(f"%{value}%"),
                CSLManualEnrichment.registration_number.ilike(f"%{value}%"),
                CSLIdentifier.id_value.ilike(f"%{value}%"),
            )
        )
    if legal_representative:
        query = query.filter(
            or_(
                CSLSubjectManualEnrichment.legal_representative.ilike(
                    f"%{legal_representative.strip()}%"
                ),
                CSLManualEnrichment.legal_representative.ilike(
                    f"%{legal_representative.strip()}%"
                ),
            )
        )
    if parent_company:
        query = query.filter(
            or_(
                CSLSubjectManualEnrichment.parent_company.ilike(f"%{parent_company.strip()}%"),
                CSLManualEnrichment.parent_company.ilike(f"%{parent_company.strip()}%"),
            )
        )
    if verification_status:
        query = query.filter(CSLSubjectManualEnrichment.verification_status == verification_status)
    if program:
        query = query.filter(CSLProgram.program_code.ilike(f"%{program.strip()}%"))
    if identifier:
        norm_identifier = normalize_identifier(identifier)
        query = query.filter(
            or_(
                CSLIdentifier.id_value.ilike(f"%{norm_identifier}%"),
                CSLSubjectManualEnrichment.unified_social_credit_code.ilike(f"%{norm_identifier}%"),
                CSLSubjectManualEnrichment.taxpayer_id.ilike(f"%{norm_identifier}%"),
                CSLSubjectManualEnrichment.registration_number.ilike(f"%{norm_identifier}%"),
            )
        )

    query = query.distinct()
    total = query.count()
    subjects = (
        query.order_by(CSLSubject.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [subject_to_list_item(subject) for subject in subjects],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


def subject_to_list_item(subject: CSLSubject) -> dict[str, Any]:
    records = [link.record for link in subject.record_links if link.record]
    source_summaries = _source_summaries(record.source for record in records)
    sources = _unique(record.source for record in records)
    jurisdictions = _unique(item["jurisdiction_label"] for item in source_summaries)
    country_values = _unique(
        value
        for record in records
        for value in [record.country_primary, *(address.country for address in record.addresses)]
    )
    programs = _unique(
        program.program_code
        for record in records
        for program in record.programs
    )
    identifiers = _unique(
        f"{identifier.id_type or 'ID'}: {identifier.id_value}"
        for record in records
        for identifier in record.identifiers
        if identifier.id_value
    )
    manual = subject.manual_enrichment
    return {
        "id": subject.id,
        "primary_name": subject.primary_name,
        "subject_type": subject.subject_type,
        "subject_type_label": subject_type_display(subject.subject_type),
        "country_primary": subject.country_primary or (country_values[0] if country_values else None),
        "country_primary_label": country_display(
            subject.country_primary or (country_values[0] if country_values else None)
        ),
        "sources": sources,
        "source_summaries": source_summaries,
        "jurisdictions_text": "; ".join(jurisdictions),
        "sources_text": "; ".join(sources[:4]) + (" ..." if len(sources) > 4 else ""),
        "countries_text": compact_unique_displays(country_values),
        "programs_text": "; ".join(programs[:5]) + (" ..." if len(programs) > 5 else ""),
        "identifiers_text": "; ".join(identifiers[:3]) + (" ..." if len(identifiers) > 3 else ""),
        "record_count": len(records),
        "aggregation_method": subject.aggregation_method,
        "chinese_name": manual.chinese_name if manual else None,
        "unified_social_credit_code": manual.unified_social_credit_code if manual else None,
        "manual_risk_level": manual.manual_risk_level if manual else "unknown",
        "manual_risk_level_label": risk_level_label(manual.manual_risk_level if manual else None),
        "verification_status": manual.verification_status if manual else "pending",
        "verification_status_label": verification_status_label(
            manual.verification_status if manual else None
        ),
        "manual_updated_at": manual.updated_at if manual else None,
        "updated_at": subject.updated_at,
        "records": [
            _record_to_subject_result_detail(link.record, link.match_method)
            for link in subject.record_links
            if link.record
        ],
    }


def record_to_list_item(record: CSLRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "name": record.name,
        "type": record.type,
        "type_label": subject_type_display(record.type),
        "source": record.source,
        "country_primary": record.country_primary,
        "country_primary_label": country_display(record.country_primary),
        "programs_text": record.programs_text,
        "license_requirement": record.license_requirement,
        "license_policy": record.license_policy,
        "federal_register_notice": record.federal_register_notice,
        "verification_status": (
            record.manual_enrichment.verification_status
            if record.manual_enrichment
            else "pending"
        ),
        "verification_status_label": verification_status_label(
            record.manual_enrichment.verification_status if record.manual_enrichment else None
        ),
        "updated_at": record.updated_at,
        "subject_id": record.subject_link.subject_id if record.subject_link else None,
    }


def get_csl_stats(db: Session) -> dict[str, Any]:
    records_count = db.query(func.count(CSLRecord.id)).scalar() or 0
    subjects_count = db.query(func.count(CSLSubject.id)).scalar() or 0
    source_count = db.query(func.count(func.distinct(CSLRecord.source))).scalar() or 0
    program_count = db.query(func.count(func.distinct(CSLProgram.program_code))).scalar() or 0
    country_count = db.query(func.count(func.distinct(CSLRecord.country_primary))).scalar() or 0
    latest_batch = db.query(CSLRecord.last_import_batch_id).order_by(CSLRecord.last_seen_at.desc()).first()
    return {
        "records_count": records_count,
        "subjects_count": subjects_count,
        "source_count": source_count,
        "program_count": program_count,
        "country_count": country_count,
        "latest_import_batch_id": latest_batch[0] if latest_batch else None,
    }


def _unique(values) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not value:
            continue
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _source_summaries(values) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for source in values:
        if not source:
            continue
        source_text = str(source).strip()
        code = source_code(source_text)
        jurisdiction_code, jurisdiction_label = source_jurisdiction(source_text)
        key = (code, jurisdiction_code)
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "source": source_text,
                "source_code": code,
                "source_label": source_display(source_text),
                "jurisdiction_code": jurisdiction_code,
                "jurisdiction_label": jurisdiction_label,
            }
        )
    return result


def _record_to_subject_result_detail(record: CSLRecord, match_method: str) -> dict[str, Any]:
    alt_names = [
        item.name
        for item in record.names
        if item.name_type not in {"primary"} and item.name
    ]
    jurisdiction_code, jurisdiction_label = source_jurisdiction(record.source)
    return {
        "id": record.id,
        "match_method": match_method,
        "name": record.name,
        "type": record.type,
        "type_label": subject_type_display(record.type),
        "source": record.source,
        "source_code": source_code(record.source),
        "source_label": source_display(record.source),
        "jurisdiction_code": jurisdiction_code,
        "jurisdiction_label": jurisdiction_label,
        "csl_id": record.csl_id,
        "entity_number": record.entity_number,
        "country_primary": record.country_primary,
        "country_primary_label": country_display(record.country_primary),
        "programs_text": record.programs_text,
        "license_requirement": record.license_requirement,
        "license_policy": record.license_policy,
        "federal_register_notice": record.federal_register_notice,
        "remarks": record.remarks,
        "start_date": record.start_date,
        "end_date": record.end_date,
        "source_list_url": record.source_list_url,
        "source_information_url": record.source_information_url,
        "alt_names": alt_names,
        "addresses": [
            {
                "raw_address": item.raw_address,
                "city": item.city,
                "state": item.state,
                "postal_code": item.postal_code,
                "country": item.country,
                "country_label": country_display(item.country),
            }
            for item in record.addresses
        ],
        "identifiers": [
            {
                "id_type": item.id_type,
                "id_value": item.id_value,
                "country": item.country,
                "country_label": country_display(item.country),
                "issue_date": item.issue_date,
                "expiration_date": item.expiration_date,
            }
            for item in record.identifiers
        ],
    }
