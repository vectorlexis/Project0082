from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.db.session import get_db
from app.models.csl import (
    CSLManualEnrichment,
    CSLName,
    CSLRecord,
    CSLSubject,
    CSLSubjectManualEnrichment,
    CSLSubjectRecord,
)
from app.schemas.csl import ImportResultOut, ManualEnrichmentIn
from app.services.csl_importer import import_csl_json
from app.services.csl_query import get_csl_stats, search_csl_records, search_csl_subjects
from app.services.csl_taxonomy import country_display, get_csl_filter_options
from app.services.normalization import normalize_name


router = APIRouter()


def templates(request: Request):
    return request.app.state.templates


@router.get("/csl/import", response_class=HTMLResponse)
def import_page(request: Request):
    return templates(request).TemplateResponse(
        request=request, name="csl_import.html", context={"request": request}
    )


@router.post("/csl/import", response_model=ImportResultOut)
def import_csl(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".json"):
        raise HTTPException(status_code=400, detail="Please upload a CSL JSON file")

    settings = get_settings()
    tmp_dir = settings.resolved_data_dir() / "imports" / "csl" / "_incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"{uuid4().hex}_{Path(file.filename).name}"
    with tmp_path.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)

    result = import_csl_json(tmp_path, file.filename, db=db)
    return ImportResultOut(**asdict(result))


@router.post("/csl/import-page", response_class=HTMLResponse)
def import_csl_from_page(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    result = import_csl(file=file, db=db)
    return templates(request).TemplateResponse(
        request=request,
        name="csl_import.html",
        context={"request": request, "result": result.model_dump()},
    )


@router.get("/csl/records", response_class=HTMLResponse)
def records_page(
    request: Request,
    search_mode: str | None = None,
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
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    filters = _subject_search_filters(
        search_mode=search_mode,
        q=q,
        name=name,
        address=address,
        source=source,
        jurisdiction=jurisdiction,
        program=program,
        country=country,
        type=type,
        identifier=identifier,
        csl_id=csl_id,
        entity_number=entity_number,
        license_requirement=license_requirement,
        license_policy=license_policy,
        federal_register_notice=federal_register_notice,
        remarks=remarks,
        start_date=start_date,
        end_date=end_date,
        chinese_name=chinese_name,
        unified_social_credit_code=unified_social_credit_code,
        taxpayer_id=taxpayer_id,
        registration_number=registration_number,
        legal_representative=legal_representative,
        parent_company=parent_company,
        verification_status=verification_status,
    )
    result = (
        search_csl_subjects(db, page=page, page_size=page_size, **filters["query"])
        if filters["has_search"]
        else _empty_subject_result(page, page_size)
    )
    wants_json = "application/json" in request.headers.get("accept", "")
    if wants_json and request.url.path == "/csl/records":
        return JSONResponse(result)
    return templates(request).TemplateResponse(
        request=request,
        name="csl_records.html",
        context={
            "request": request,
            "result": result,
            "filters": filters["display"],
            "filter_options": get_csl_filter_options(db),
            "has_search": filters["has_search"],
            "mode": "subjects",
        },
    )


@router.get("/csl/subjects", response_class=HTMLResponse)
def subjects_page(
    request: Request,
    search_mode: str | None = None,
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
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    filters = _subject_search_filters(
        search_mode=search_mode,
        q=q,
        name=name,
        address=address,
        source=source,
        jurisdiction=jurisdiction,
        program=program,
        country=country,
        type=type,
        identifier=identifier,
        csl_id=csl_id,
        entity_number=entity_number,
        license_requirement=license_requirement,
        license_policy=license_policy,
        federal_register_notice=federal_register_notice,
        remarks=remarks,
        start_date=start_date,
        end_date=end_date,
        chinese_name=chinese_name,
        unified_social_credit_code=unified_social_credit_code,
        taxpayer_id=taxpayer_id,
        registration_number=registration_number,
        legal_representative=legal_representative,
        parent_company=parent_company,
        verification_status=verification_status,
    )
    result = (
        search_csl_subjects(db, page=page, page_size=page_size, **filters["query"])
        if filters["has_search"]
        else _empty_subject_result(page, page_size)
    )
    return templates(request).TemplateResponse(
        request=request,
        name="csl_records.html",
        context={
            "request": request,
            "result": result,
            "filters": filters["display"],
            "filter_options": get_csl_filter_options(db),
            "has_search": filters["has_search"],
            "mode": "subjects",
        },
    )


@router.get("/api/csl/records")
def records_api(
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
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return search_csl_records(
        db,
        q=q,
        source=source,
        program=program,
        country=country,
        type=type,
        identifier=identifier,
        license_requirement=license_requirement,
        license_policy=license_policy,
        federal_register_notice=federal_register_notice,
        verification_status=verification_status,
        page=page,
        page_size=page_size,
    )


@router.get("/api/csl/subjects")
def subjects_api(
    search_mode: str | None = None,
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
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    filters = _subject_search_filters(
        search_mode=search_mode,
        q=q,
        name=name,
        address=address,
        source=source,
        jurisdiction=jurisdiction,
        program=program,
        country=country,
        type=type,
        identifier=identifier,
        csl_id=csl_id,
        entity_number=entity_number,
        license_requirement=license_requirement,
        license_policy=license_policy,
        federal_register_notice=federal_register_notice,
        remarks=remarks,
        start_date=start_date,
        end_date=end_date,
        chinese_name=chinese_name,
        unified_social_credit_code=unified_social_credit_code,
        taxpayer_id=taxpayer_id,
        registration_number=registration_number,
        legal_representative=legal_representative,
        parent_company=parent_company,
        verification_status=verification_status,
    )
    if not filters["has_search"]:
        return _empty_subject_result(page, page_size)
    return search_csl_subjects(db, page=page, page_size=page_size, **filters["query"])


@router.get("/csl/subjects/{subject_id}", response_class=HTMLResponse)
def subject_detail(request: Request, subject_id: str, db: Session = Depends(get_db)):
    subject = _get_subject(db, subject_id)
    wants_json = "application/json" in request.headers.get("accept", "")
    if wants_json:
        return JSONResponse(subject_to_detail(subject))
    return templates(request).TemplateResponse(
        request=request,
        name="csl_subject_detail.html",
        context={"request": request, "subject": subject, "country_display": country_display},
    )


@router.get("/api/csl/subjects/{subject_id}")
def subject_detail_api(subject_id: str, db: Session = Depends(get_db)):
    return subject_to_detail(_get_subject(db, subject_id))


@router.post("/api/csl/subjects/{subject_id}/manual-enrichment")
def upsert_subject_manual_enrichment(
    subject_id: str,
    payload: ManualEnrichmentIn,
    db: Session = Depends(get_db),
):
    subject = _get_subject(db, subject_id)
    enrichment = subject.manual_enrichment or CSLSubjectManualEnrichment(subject_id=subject_id)
    for field, value in payload.model_dump().items():
        setattr(enrichment, field, value)
    if enrichment.verification_status != "pending":
        enrichment.verified_at = datetime.now(timezone.utc)
    db.add(enrichment)
    db.commit()
    return {"status": "success", "subject_id": subject_id}


@router.post("/csl/subjects/{subject_id}/manual-enrichment-form")
def upsert_subject_manual_enrichment_form(
    subject_id: str,
    chinese_name: str | None = Form(None),
    unified_social_credit_code: str | None = Form(None),
    taxpayer_id: str | None = Form(None),
    registration_number: str | None = Form(None),
    legal_representative: str | None = Form(None),
    business_scope: str | None = Form(None),
    parent_company: str | None = Form(None),
    manual_risk_level: str = Form("unknown"),
    evidence_urls: str | None = Form(None),
    manual_notes: str | None = Form(None),
    verified_by: str | None = Form(None),
    db: Session = Depends(get_db),
):
    urls = [url.strip() for url in (evidence_urls or "").splitlines() if url.strip()]
    payload = ManualEnrichmentIn(
        chinese_name=chinese_name,
        unified_social_credit_code=unified_social_credit_code,
        taxpayer_id=taxpayer_id,
        registration_number=registration_number,
        legal_representative=legal_representative,
        business_scope=business_scope,
        parent_company=parent_company,
        manual_risk_level=manual_risk_level,
        verification_status="verified",
        evidence_urls_json=urls,
        manual_notes=manual_notes,
        verified_by=verified_by,
    )
    upsert_subject_manual_enrichment(subject_id, payload, db)
    return RedirectResponse(url=f"/csl/subjects/{subject_id}", status_code=303)


@router.get("/csl/records/{record_id}", response_class=HTMLResponse)
def record_detail(request: Request, record_id: str, db: Session = Depends(get_db)):
    record = _get_record(db, record_id)
    wants_json = "application/json" in request.headers.get("accept", "")
    if wants_json:
        return JSONResponse(record_to_detail(record))
    return templates(request).TemplateResponse(
        request=request,
        name="csl_detail.html",
        context={"request": request, "record": record, "country_display": country_display},
    )


@router.get("/api/csl/records/{record_id}")
def record_detail_api(record_id: str, db: Session = Depends(get_db)):
    return record_to_detail(_get_record(db, record_id))


@router.get("/csl/records/{record_id}/raw")
def record_raw(record_id: str, db: Session = Depends(get_db)):
    record = _get_record(db, record_id)
    return JSONResponse(record.raw_payload_json)


@router.post("/csl/records/{record_id}/manual-enrichment")
def upsert_manual_enrichment(
    record_id: str,
    payload: ManualEnrichmentIn,
    db: Session = Depends(get_db),
):
    record = _get_record(db, record_id)
    enrichment = record.manual_enrichment or CSLManualEnrichment(record_id=record_id)
    for field, value in payload.model_dump().items():
        setattr(enrichment, field, value)
    if enrichment.verification_status != "pending":
        enrichment.verified_at = datetime.now(timezone.utc)
    db.add(enrichment)
    if record.subject_link:
        subject_enrichment = (
            db.query(CSLSubjectManualEnrichment)
            .filter(CSLSubjectManualEnrichment.subject_id == record.subject_link.subject_id)
            .first()
            or CSLSubjectManualEnrichment(subject_id=record.subject_link.subject_id)
        )
        for field, value in payload.model_dump().items():
            setattr(subject_enrichment, field, value)
        if subject_enrichment.verification_status != "pending":
            subject_enrichment.verified_at = datetime.now(timezone.utc)
        db.add(subject_enrichment)
    db.flush()
    if enrichment.chinese_name:
        normalized = normalize_name(enrichment.chinese_name)
        existing = (
            db.query(CSLName)
            .filter(
                CSLName.record_id == record_id,
                CSLName.normalized_name == normalized,
                CSLName.name_type == "manual_cn",
            )
            .first()
        )
        if not existing:
            db.add(
                CSLName(
                    record_id=record_id,
                    name=enrichment.chinese_name,
                    normalized_name=normalized,
                    name_type="manual_cn",
                    language="zh",
                    is_official=False,
                )
            )
    db.commit()
    return {"status": "success", "record_id": record_id}


@router.post("/csl/records/{record_id}/manual-enrichment-form")
def upsert_manual_enrichment_form(
    record_id: str,
    chinese_name: str | None = Form(None),
    unified_social_credit_code: str | None = Form(None),
    taxpayer_id: str | None = Form(None),
    registration_number: str | None = Form(None),
    legal_representative: str | None = Form(None),
    business_scope: str | None = Form(None),
    parent_company: str | None = Form(None),
    manual_risk_level: str = Form("unknown"),
    evidence_urls: str | None = Form(None),
    manual_notes: str | None = Form(None),
    verified_by: str | None = Form(None),
    db: Session = Depends(get_db),
):
    urls = [url.strip() for url in (evidence_urls or "").splitlines() if url.strip()]
    payload = ManualEnrichmentIn(
        chinese_name=chinese_name,
        unified_social_credit_code=unified_social_credit_code,
        taxpayer_id=taxpayer_id,
        registration_number=registration_number,
        legal_representative=legal_representative,
        business_scope=business_scope,
        parent_company=parent_company,
        manual_risk_level=manual_risk_level,
        verification_status="verified",
        evidence_urls_json=urls,
        manual_notes=manual_notes,
        verified_by=verified_by,
    )
    upsert_manual_enrichment(record_id, payload, db)
    return RedirectResponse(url=f"/csl/records/{record_id}", status_code=303)


@router.get("/csl/stats")
def csl_stats(db: Session = Depends(get_db)):
    return get_csl_stats(db)


def _subject_search_filters(**raw: str | None) -> dict[str, Any]:
    simple_keys = {"q"}
    advanced_keys = {
        "name",
        "address",
        "source",
        "jurisdiction",
        "program",
        "country",
        "type",
        "identifier",
        "csl_id",
        "entity_number",
        "license_requirement",
        "license_policy",
        "federal_register_notice",
        "remarks",
        "start_date",
        "end_date",
        "chinese_name",
        "unified_social_credit_code",
        "taxpayer_id",
        "registration_number",
        "legal_representative",
        "parent_company",
        "verification_status",
    }
    cleaned = {key: _clean(value) for key, value in raw.items()}
    requested_mode = (cleaned.get("search_mode") or "").lower()
    advanced_has_value = any(cleaned.get(key) for key in advanced_keys)
    if requested_mode == "advanced" or (requested_mode not in {"simple", "advanced"} and advanced_has_value and not cleaned.get("q")):
        mode = "advanced"
    else:
        mode = "simple"

    query = {
        key: cleaned.get(key)
        for key in (advanced_keys if mode == "advanced" else simple_keys)
        if cleaned.get(key)
    }
    display = {key: cleaned.get(key) or "" for key in simple_keys | advanced_keys}
    display["search_mode"] = mode
    return {
        "display": display,
        "query": query,
        "has_search": bool(query),
    }


def _empty_subject_result(page: int, page_size: int) -> dict[str, Any]:
    return {"items": [], "total": 0, "page": max(page, 1), "page_size": page_size, "pages": 0}


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _get_record(db: Session, record_id: str) -> CSLRecord:
    record = (
        db.query(CSLRecord)
        .options(
            selectinload(CSLRecord.names),
            selectinload(CSLRecord.addresses),
            selectinload(CSLRecord.identifiers),
            selectinload(CSLRecord.programs),
            selectinload(CSLRecord.manual_enrichment),
            selectinload(CSLRecord.subject_link).selectinload(CSLSubjectRecord.subject),
        )
        .filter(CSLRecord.id == record_id)
        .first()
    )
    if not record:
        raise HTTPException(status_code=404, detail="CSL record not found")
    return record


def record_to_detail(record: CSLRecord) -> dict:
    return {
        "id": record.id,
        "source_record_key": record.source_record_key,
        "subject_id": record.subject_link.subject_id if record.subject_link else None,
        "csl_id": record.csl_id,
        "entity_number": record.entity_number,
        "source": record.source,
        "type": record.type,
        "name": record.name,
        "country_primary": record.country_primary,
        "programs_text": record.programs_text,
        "license_requirement": record.license_requirement,
        "license_policy": record.license_policy,
        "federal_register_notice": record.federal_register_notice,
        "names": [
            {"name": item.name, "name_type": item.name_type, "language": item.language}
            for item in record.names
        ],
        "addresses": [
            {
                "raw_address": item.raw_address,
                "city": item.city,
                "state": item.state,
                "postal_code": item.postal_code,
                "country": item.country,
            }
            for item in record.addresses
        ],
        "identifiers": [
            {
                "id_type": item.id_type,
                "id_value": item.id_value,
                "country": item.country,
                "issue_date": item.issue_date,
                "expiration_date": item.expiration_date,
            }
            for item in record.identifiers
        ],
        "programs": [item.program_code for item in record.programs],
        "manual_enrichment": (
            {
                "chinese_name": record.manual_enrichment.chinese_name,
                "unified_social_credit_code": record.manual_enrichment.unified_social_credit_code,
                "taxpayer_id": record.manual_enrichment.taxpayer_id,
                "registration_number": record.manual_enrichment.registration_number,
                "verification_status": record.manual_enrichment.verification_status,
                "manual_risk_level": record.manual_enrichment.manual_risk_level,
                "verified_at": (
                    record.manual_enrichment.verified_at.isoformat()
                    if record.manual_enrichment.verified_at
                    else None
                ),
            }
            if record.manual_enrichment
            else None
        ),
        "raw_payload_json": json.dumps(record.raw_payload_json, ensure_ascii=False, indent=2),
    }


def _get_subject(db: Session, subject_id: str) -> CSLSubject:
    subject = (
        db.query(CSLSubject)
        .options(
            selectinload(CSLSubject.manual_enrichment),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.names),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.addresses),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.identifiers),
            selectinload(CSLSubject.record_links)
            .selectinload(CSLSubjectRecord.record)
            .selectinload(CSLRecord.programs),
        )
        .filter(CSLSubject.id == subject_id)
        .first()
    )
    if not subject:
        raise HTTPException(status_code=404, detail="CSL subject not found")
    return subject


def subject_to_detail(subject: CSLSubject) -> dict:
    records = [link.record for link in subject.record_links if link.record]
    return {
        "id": subject.id,
        "subject_key": subject.subject_key,
        "primary_name": subject.primary_name,
        "subject_type": subject.subject_type,
        "country_primary": subject.country_primary,
        "aggregation_method": subject.aggregation_method,
        "manual_enrichment": (
            {
                "chinese_name": subject.manual_enrichment.chinese_name,
                "unified_social_credit_code": subject.manual_enrichment.unified_social_credit_code,
                "taxpayer_id": subject.manual_enrichment.taxpayer_id,
                "registration_number": subject.manual_enrichment.registration_number,
                "verification_status": subject.manual_enrichment.verification_status,
                "manual_risk_level": subject.manual_enrichment.manual_risk_level,
                "verified_at": (
                    subject.manual_enrichment.verified_at.isoformat()
                    if subject.manual_enrichment.verified_at
                    else None
                ),
            }
            if subject.manual_enrichment
            else None
        ),
        "records": [record_to_detail(record) for record in records],
    }
