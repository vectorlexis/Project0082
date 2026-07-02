from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.change_event import ChangeEvent
from app.models.csl import (
    CSLAddress,
    CSLIdentifier,
    CSLImportBatch,
    CSLManualEnrichment,
    CSLName,
    CSLProgram,
    CSLRecord,
)
from app.services.normalization import (
    normalize_address,
    normalize_identifier,
    normalize_name,
    stable_json_hash,
)
from app.services.csl_taxonomy import normalize_country_code
from app.services.csl_subjects import assign_subject_for_record


@dataclass(slots=True)
class ImportResult:
    batch_id: str
    status: str
    total_records: int
    inserted_records: int
    updated_records: int
    unchanged_records: int
    failed_records: int
    error_message: str | None = None
    duplicate_of_batch_id: str | None = None


def sha256_file(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_filename(filename: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", filename.strip())
    return cleaned or "upload.json"


def generate_source_record_key(record: dict[str, Any]) -> str:
    values = [
        record.get("source"),
        record.get("id"),
        record.get("entity_number"),
        record.get("name"),
        record.get("type") or "Unknown",
        record.get("source_list_url"),
    ]
    payload = "|".join("" if value is None else str(value) for value in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def import_csl_json(
    file_path: Path,
    original_filename: str,
    db: Session | None = None,
    data_dir: Path | None = None,
) -> ImportResult:
    owns_session = db is None
    session = db or SessionLocal()
    try:
        return _import_csl_json(session, Path(file_path), original_filename, data_dir=data_dir)
    finally:
        if owns_session:
            session.close()


def _import_csl_json(
    db: Session, file_path: Path, original_filename: str, data_dir: Path | None = None
) -> ImportResult:
    settings = get_settings()
    base_data_dir = data_dir or settings.resolved_data_dir()
    file_sha = sha256_file(file_path)
    stored_path = _store_import_file(file_path, original_filename, base_data_dir)

    batch = CSLImportBatch(
        original_filename=original_filename,
        stored_file_path=str(stored_path),
        file_sha256=file_sha,
        status="processing",
    )
    db.add(batch)
    db.commit()

    existing_batch = db.execute(
        select(CSLImportBatch)
        .where(
            CSLImportBatch.file_sha256 == file_sha,
            CSLImportBatch.status == "success",
            CSLImportBatch.id != batch.id,
        )
        .order_by(desc(CSLImportBatch.uploaded_at))
    ).scalars().first()
    if existing_batch:
        batch.status = "success"
        batch.total_records = existing_batch.total_records
        batch.unchanged_records = existing_batch.total_records
        batch.error_message = f"File already imported in batch {existing_batch.id}"
        db.commit()
        return ImportResult(
            batch_id=batch.id,
            status=batch.status,
            total_records=batch.total_records,
            inserted_records=0,
            updated_records=0,
            unchanged_records=batch.unchanged_records,
            failed_records=0,
            error_message=batch.error_message,
            duplicate_of_batch_id=existing_batch.id,
        )

    try:
        raw_text = file_path.read_text(encoding="utf-8-sig")
        payload = json.loads(raw_text)
    except Exception as exc:
        batch.status = "failed"
        batch.error_message = f"Invalid JSON: {exc}"
        db.commit()
        return ImportResult(batch.id, batch.status, 0, 0, 0, 0, 0, batch.error_message)

    records = _extract_csl_records(payload)
    if records is None:
        batch.status = "failed"
        batch.error_message = "CSL JSON root must be an array or an object with a results array"
        db.commit()
        return ImportResult(batch.id, batch.status, 0, 0, 0, 0, 0, batch.error_message)

    total = len(records)
    inserted = updated = unchanged = failed = 0
    errors: list[str] = []

    for index, item in enumerate(records, start=1):
        if not isinstance(item, dict):
            failed += 1
            errors.append(f"Record {index}: expected object")
            continue
        try:
            status = _upsert_record(db, item, batch.id)
            if status == "inserted":
                inserted += 1
            elif status == "updated":
                updated += 1
            else:
                unchanged += 1
            db.commit()
        except Exception as exc:
            db.rollback()
            failed += 1
            errors.append(f"Record {index}: {exc}")

    batch.total_records = total
    batch.inserted_records = inserted
    batch.updated_records = updated
    batch.unchanged_records = unchanged
    batch.failed_records = failed
    batch.status = "success" if failed == 0 else ("partial" if inserted or updated or unchanged else "failed")
    batch.error_message = "\n".join(errors[:20]) if errors else None
    db.commit()

    return ImportResult(
        batch_id=batch.id,
        status=batch.status,
        total_records=total,
        inserted_records=inserted,
        updated_records=updated,
        unchanged_records=unchanged,
        failed_records=failed,
        error_message=batch.error_message,
    )


def _extract_csl_records(payload: Any) -> list[Any] | None:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
        return payload["results"]
    return None


def _store_import_file(file_path: Path, original_filename: str, data_dir: Path) -> Path:
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    target_dir = data_dir / "imports" / "csl" / today
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"{datetime.now(timezone.utc).strftime('%H%M%S')}_{uuid4().hex}_{safe_filename(original_filename)}"
    shutil.copy2(file_path, target_path)
    return target_path


def _upsert_record(db: Session, payload: dict[str, Any], batch_id: str) -> str:
    now = datetime.now(timezone.utc)
    source_record_key = generate_source_record_key(payload)
    payload_hash = stable_json_hash(payload)
    existing = db.execute(
        select(CSLRecord).where(CSLRecord.source_record_key == source_record_key)
    ).scalars().first()

    if existing is None:
        record = CSLRecord(
            source_record_key=source_record_key,
            raw_payload_json=payload,
            payload_hash=payload_hash,
            first_seen_at=now,
            last_seen_at=now,
            last_import_batch_id=batch_id,
            **_record_fields(payload),
        )
        db.add(record)
        db.flush()
        _rebuild_child_rows(db, record, payload)
        _ensure_manual_enrichment(db, record.id)
        assign_subject_for_record(db, record, payload)
        _add_change_event(
            db,
            event_type="csl_record_added",
            severity="low",
            title=f"New CSL record: {record.name or record.csl_id or record.id}",
            description="A new official CSL record was imported.",
            related_id=record.id,
            source=record.source,
            metadata={"source_record_key": source_record_key, "payload_hash": payload_hash},
        )
        return "inserted"

    if existing.payload_hash == payload_hash:
        existing.last_seen_at = now
        existing.last_import_batch_id = batch_id
        assign_subject_for_record(db, existing, payload)
        return "unchanged"

    for key, value in _record_fields(payload).items():
        setattr(existing, key, value)
    existing.raw_payload_json = payload
    existing.payload_hash = payload_hash
    existing.last_seen_at = now
    existing.last_import_batch_id = batch_id
    _rebuild_child_rows(db, existing, payload)
    assign_subject_for_record(db, existing, payload)
    _add_change_event(
        db,
        event_type="csl_record_updated",
        severity="medium",
        title=f"Updated CSL record: {existing.name or existing.csl_id or existing.id}",
        description="An existing official CSL record changed payload hash.",
        related_id=existing.id,
        source=existing.source,
        metadata={"source_record_key": source_record_key, "payload_hash": payload_hash},
    )
    return "updated"


def _record_fields(payload: dict[str, Any]) -> dict[str, Any]:
    programs = _as_string_list(payload.get("programs"))
    name = _str_or_none(payload.get("name"))
    record_type = _str_or_none(payload.get("type")) or "Unknown"
    return {
        "csl_id": _str_or_none(payload.get("id")),
        "entity_number": _str_or_none(payload.get("entity_number")),
        "source": _str_or_none(payload.get("source")),
        "source_list_url": _str_or_none(payload.get("source_list_url")),
        "source_information_url": _str_or_none(payload.get("source_information_url")),
        "type": record_type,
        "name": name,
        "normalized_name": normalize_name(name),
        "remarks": _str_or_none(payload.get("remarks")),
        "programs_text": "; ".join(programs) if programs else None,
        "license_requirement": _str_or_none(payload.get("license_requirement")),
        "license_policy": _str_or_none(payload.get("license_policy")),
        "federal_register_notice": _str_or_none(payload.get("federal_register_notice")),
        "start_date": _str_or_none(payload.get("start_date")),
        "end_date": _str_or_none(payload.get("end_date")),
        "country_primary": normalize_country_code(_infer_country(payload)),
    }


def _rebuild_child_rows(db: Session, record: CSLRecord, payload: dict[str, Any]) -> None:
    db.query(CSLName).filter(CSLName.record_id == record.id).delete()
    db.query(CSLAddress).filter(CSLAddress.record_id == record.id).delete()
    db.query(CSLIdentifier).filter(CSLIdentifier.record_id == record.id).delete()
    db.query(CSLProgram).filter(CSLProgram.record_id == record.id).delete()
    db.flush()

    seen_names: set[tuple[str, str]] = set()
    if record.name:
        _add_name(db, record.id, record.name, "primary", "en", True, seen_names)
    for alt_name in _extract_names(payload.get("alt_names")):
        _add_name(db, record.id, alt_name, "alt", "unknown", True, seen_names)

    for address in _extract_addresses(payload.get("addresses")):
        db.add(CSLAddress(record_id=record.id, **address))

    for identifier in _extract_identifiers(payload.get("ids")):
        db.add(CSLIdentifier(record_id=record.id, **identifier))

    for program in _as_string_list(payload.get("programs")):
        db.add(CSLProgram(record_id=record.id, program_code=program))


def _add_name(
    db: Session,
    record_id: str,
    name: str,
    name_type: str,
    language: str,
    is_official: bool,
    seen: set[tuple[str, str]],
) -> None:
    normalized = normalize_name(name)
    if not normalized:
        return
    key = (normalized, name_type)
    if key in seen:
        return
    seen.add(key)
    db.add(
        CSLName(
            record_id=record_id,
            name=name,
            normalized_name=normalized,
            name_type=name_type,
            language=language,
            is_official=is_official,
        )
    )


def _ensure_manual_enrichment(db: Session, record_id: str) -> None:
    exists = db.execute(
        select(CSLManualEnrichment).where(CSLManualEnrichment.record_id == record_id)
    ).scalars().first()
    if exists is None:
        db.add(CSLManualEnrichment(record_id=record_id))


def _add_change_event(
    db: Session,
    event_type: str,
    severity: str,
    title: str,
    description: str,
    related_id: str,
    source: str | None,
    metadata: dict[str, Any],
) -> None:
    db.add(
        ChangeEvent(
            event_type=event_type,
            severity=severity,
            title=title,
            description=description,
            related_table="csl_records",
            related_id=related_id,
            source=source,
            event_date=datetime.now(timezone.utc),
            metadata_json=metadata,
        )
    )


def _extract_names(value: Any) -> list[str]:
    result: list[str] = []
    if not value:
        return result
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                result.append(item)
            elif isinstance(item, dict):
                name = _first_present(item, ["name", "alt_name", "alias"])
                if name:
                    result.append(str(name))
    elif isinstance(value, str):
        result.append(value)
    return [name for name in result if name]


def _extract_addresses(value: Any) -> list[dict[str, Any]]:
    if not value:
        return []
    items = value if isinstance(value, list) else [value]
    addresses: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            raw = item
            addresses.append(
                {
                    "raw_address": raw,
                    "city": None,
                    "state": None,
                    "postal_code": None,
                    "country": None,
                    "normalized_address": normalize_address(raw),
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        country = normalize_country_code(_str_or_none(_first_present(item, ["country", "country_name"])))
        city = _str_or_none(_first_present(item, ["city", "town"]))
        state = _str_or_none(_first_present(item, ["state", "province", "region"]))
        postal = _str_or_none(_first_present(item, ["postal_code", "zip", "zip_code"]))
        raw = _str_or_none(_first_present(item, ["raw_address", "address", "full_address"]))
        if not raw:
            raw = ", ".join(
                part
                for part in [
                    _str_or_none(item.get("address1")),
                    _str_or_none(item.get("address2")),
                    city,
                    state,
                    postal,
                    country,
                ]
                if part
            )
        addresses.append(
            {
                "raw_address": raw or None,
                "city": city,
                "state": state,
                "postal_code": postal,
                "country": country,
                "normalized_address": normalize_address(raw),
            }
        )
    return addresses


def _extract_identifiers(value: Any) -> list[dict[str, Any]]:
    if not value:
        return []
    items = value if isinstance(value, list) else [value]
    identifiers: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            identifiers.append(
                {
                    "id_type": "unknown",
                    "id_value": normalize_identifier(item),
                    "country": None,
                    "issue_date": None,
                    "expiration_date": None,
                    "is_official": True,
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        raw_value = _first_present(item, ["id", "number", "value", "id_value", "identifier"])
        identifiers.append(
            {
                "id_type": _str_or_none(
                    _first_present(item, ["type", "id_type", "identifier_type", "name"])
                ),
                "id_value": normalize_identifier(_str_or_none(raw_value)),
                    "country": normalize_country_code(_str_or_none(_first_present(item, ["country", "country_name"]))),
                "issue_date": _str_or_none(_first_present(item, ["issue_date", "issued_date"])),
                "expiration_date": _str_or_none(
                    _first_present(item, ["expiration_date", "expiry_date", "expire_date"])
                ),
                "is_official": True,
            }
        )
    return [identifier for identifier in identifiers if identifier["id_value"]]


def _infer_country(payload: dict[str, Any]) -> str | None:
    for address in _extract_addresses(payload.get("addresses")):
        if address.get("country"):
            return address["country"]
    for key in ("nationality", "citizenship", "country"):
        value = payload.get(key)
        if isinstance(value, list) and value:
            return _str_or_none(value[0])
        if value:
            return _str_or_none(value)
    return None


def _as_string_list(value: Any) -> list[str]:
    if not value:
        return []
    items = value if isinstance(value, list) else [value]
    result: list[str] = []
    for item in items:
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = _str_or_none(_first_present(item, ["program", "program_code", "code", "name"])) or ""
        else:
            text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def _first_present(data: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return None


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
