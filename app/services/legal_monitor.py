from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.change_event import ChangeEvent
from app.models.legal import LegalDocument, LegalDocumentVersion, LegalFetchRun, LegalSource
from app.services.llm_analysis_service import analyze_legal_document
from app.services.content_extraction import validate_extracted_content
from app.services.normalization import stable_json_hash, stable_text_hash
from app.services.run_log import record_run_log

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ParsedLegalItem:
    document_key: str
    title: str
    document_type: str = "unknown"
    official_url: str | None = None
    html_url: str | None = None
    pdf_url: str | None = None
    xml_url: str | None = None
    published_date: str | None = None
    effective_date: str | None = None
    agency_names_text: str | None = None
    abstract: str | None = None
    raw_metadata: dict[str, Any] | None = None
    raw_content: str | None = None
    markdown: str | None = None
    content_text: str | None = None
    content_status: str = "ready"
    content_error: str | None = None
    fetched_content_url: str | None = None


class LegalParser(Protocol):
    def fetch(self, start_date: date | None = None, end_date: date | None = None) -> list[ParsedLegalItem]:
        ...


@dataclass(slots=True)
class LegalRunResult:
    source_id: str
    status: str
    items_seen: int
    items_added: int
    items_updated: int
    error_message: str | None = None


def generate_document_key(
    jurisdiction: str,
    authority: str,
    stable_id: str | None,
    official_url: str | None,
    title: str | None,
    published_date: str | None,
) -> str:
    return stable_json_hash(
        {
            "jurisdiction": jurisdiction,
            "authority": authority,
            "stable_id": stable_id or "",
            "official_url": official_url or "",
            "title": title or "",
            "published_date": published_date or "",
        }
    )


def seed_default_legal_sources(db: Session) -> None:
    settings = get_settings()
    defaults = [
        {
            "jurisdiction": "US",
            "authority": "Federal Register",
            "name": "Federal Register export control and sanctions monitor",
            "source_type": "api",
            "base_url": settings.federal_register_base_url,
            "parser_name": "federal_register",
            "keywords_json": [
                "export control",
                "Export Administration Regulations",
                "EAR",
                "Entity List",
                "Unverified List",
                "Denied Persons List",
                "Military End User",
                "BIS",
                "OFAC",
                "sanctions",
                "Specially Designated Nationals",
                "SDN",
                "foreign direct product rule",
                "advanced computing",
                "semiconductor",
                "Russia",
                "China",
                "Iran",
                "North Korea",
                "dual-use",
            ],
        },
        {
            "jurisdiction": "US",
            "authority": "eCFR",
            "name": "eCFR EAR current text monitor",
            "source_type": "html",
            "base_url": settings.ecfr_base_url,
            "parser_name": "ecfr",
            "keywords_json": ["734", "736", "740", "742", "744", "746", "772", "774"],
        },
        {
            "jurisdiction": "EU",
            "authority": "EUR-Lex",
            "name": "EUR-Lex Official Journal L series monitor",
            "source_type": "rss",
            "base_url": settings.eurlex_l_series_rss_url,
            "parser_name": "eurlex",
            "keywords_json": [
                "sanctions",
                "restrictive measures",
                "Council Regulation",
                "Council Decision",
                "Commission Implementing Regulation",
                "dual-use",
                "Regulation (EU) 2021/821",
                "Annex I",
                "export control",
                "Russia",
                "Iran",
                "North Korea",
                "China",
            ],
        },
        {
            "jurisdiction": "EU",
            "authority": "European Commission",
            "name": "EU dual-use trade and economic security monitor",
            "source_type": "html",
            "base_url": settings.eu_trade_dual_use_url,
            "parser_name": "eu_trade",
            "keywords_json": ["dual-use", "export control", "control list", "guidance"],
        },
    ]
    for item in defaults:
        exists = (
            db.query(LegalSource)
            .filter(LegalSource.parser_name == item["parser_name"], LegalSource.name == item["name"])
            .first()
        )
        if not exists:
            db.add(LegalSource(enabled=True, fetch_interval_minutes=1440, **item))
    db.commit()


def upsert_legal_document(
    db: Session,
    source: LegalSource,
    item: ParsedLegalItem,
    data_dir: Path | None = None,
    run_llm: bool = True,
) -> str:
    base_data_dir = data_dir or get_settings().resolved_data_dir()
    content_text = item.content_text or item.abstract or item.markdown or ""
    markdown = item.markdown or content_text
    content_status = item.content_status or "ready"
    content_error = item.content_error
    if content_status == "ready":
        is_valid, validation_error = validate_extracted_content(content_text, markdown)
        if not is_valid:
            content_status = "metadata_only"
            content_error = validation_error
    content_length = max(len(content_text or ""), len(markdown or ""))
    if content_status == "ready":
        content_hash = stable_text_hash(content_text + "\n" + markdown)
        markdown_to_write = markdown
    else:
        content_hash = stable_json_hash(
            {
                "document_key": item.document_key,
                "status": content_status,
                "error": content_error,
                "metadata": item.raw_metadata,
            }
        )
        markdown_to_write = None
        content_text = item.abstract or ""
    raw_path, markdown_path = _write_legal_files(
        base_data_dir, source, item, content_hash, markdown_to_write
    )
    existing = db.execute(
        select(LegalDocument).where(LegalDocument.document_key == item.document_key)
    ).scalars().first()

    if existing is None:
        document = LegalDocument(
            source_id=source.id,
            jurisdiction=source.jurisdiction,
            authority=source.authority,
            document_key=item.document_key,
            title=item.title,
            document_type=item.document_type,
            official_url=item.official_url,
            html_url=item.html_url,
            pdf_url=item.pdf_url,
            xml_url=item.xml_url,
            published_date=item.published_date,
            effective_date=item.effective_date,
            agency_names_text=item.agency_names_text,
            abstract=item.abstract,
            raw_metadata_json=item.raw_metadata,
            raw_file_path=str(raw_path),
            markdown_path=str(markdown_path) if markdown_path else None,
            content_text=content_text,
            content_hash=content_hash,
            content_status=content_status,
            content_error=content_error,
            content_length=content_length,
            fetched_content_url=item.fetched_content_url,
        )
        db.add(document)
        db.flush()
        db.add(
            LegalDocumentVersion(
                document_id=document.id,
                version_no=1,
                content_hash=content_hash,
                raw_file_path=str(raw_path),
                markdown_path=str(markdown_path) if markdown_path else None,
                diff_text=None,
            )
        )
        _add_legal_event(db, "legal_doc_added", "medium", document, "New legal document found.")
        db.commit()
        db.refresh(document)
        if content_status != "ready":
            record_run_log(
                db,
                "legal_content",
                content_status,
                content_error or "Legal document saved without usable full text.",
                related_table="legal_documents",
                related_id=document.id,
                path=str(raw_path),
                details={"title": document.title, "url": item.fetched_content_url or item.official_url},
            )
        if run_llm and document.content_status == "ready":
            analyze_legal_document(db, document)
        return "added"

    existing.last_seen_at = datetime.now(timezone.utc)
    if existing.content_hash == content_hash:
        db.commit()
        return "unchanged"

    old_text = existing.content_text or ""
    diff_text = "\n".join(
        difflib.unified_diff(
            old_text.splitlines(),
            content_text.splitlines(),
            fromfile="previous",
            tofile="current",
            lineterm="",
        )
    )
    for field_name in (
        "title",
        "document_type",
        "official_url",
        "html_url",
        "pdf_url",
        "xml_url",
        "published_date",
        "effective_date",
        "agency_names_text",
        "abstract",
    ):
        setattr(existing, field_name, getattr(item, field_name))
    existing.raw_metadata_json = item.raw_metadata
    existing.raw_file_path = str(raw_path)
    existing.markdown_path = str(markdown_path) if markdown_path else None
    existing.content_text = content_text
    existing.content_hash = content_hash
    existing.content_status = content_status
    existing.content_error = content_error
    existing.content_length = content_length
    existing.fetched_content_url = item.fetched_content_url
    version_no = (
        db.query(LegalDocumentVersion)
        .filter(LegalDocumentVersion.document_id == existing.id)
        .count()
        + 1
    )
    db.add(
        LegalDocumentVersion(
            document_id=existing.id,
            version_no=version_no,
            content_hash=content_hash,
            raw_file_path=str(raw_path),
            markdown_path=str(markdown_path) if markdown_path else None,
            diff_text=diff_text[:50000],
        )
    )
    _add_legal_event(db, "legal_doc_updated", "high", existing, "Legal document content changed.")
    db.commit()
    db.refresh(existing)
    if content_status != "ready":
        record_run_log(
            db,
            "legal_content",
            content_status,
            content_error or "Legal document updated without usable full text.",
            related_table="legal_documents",
            related_id=existing.id,
            path=str(raw_path),
            details={"title": existing.title, "url": item.fetched_content_url or item.official_url},
        )
    if run_llm and existing.content_status == "ready":
        analyze_legal_document(db, existing)
    return "updated"


def run_source_monitor(
    db: Session,
    source: LegalSource,
    start_date: date | None = None,
    end_date: date | None = None,
    data_dir: Path | None = None,
    run_llm: bool = True,
) -> LegalRunResult:
    run = LegalFetchRun(source_id=source.id, status="success")
    db.add(run)
    db.commit()
    added = updated = seen = 0
    try:
        parser = build_parser(source)
        items = parser.fetch(start_date=start_date, end_date=end_date)
        seen = len(items)
        for item in items:
            status = upsert_legal_document(db, source, item, data_dir=data_dir, run_llm=run_llm)
            if status == "added":
                added += 1
            elif status == "updated":
                updated += 1
        run.status = "success"
        run.items_seen = seen
        run.items_added = added
        run.items_updated = updated
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        return LegalRunResult(source.id, "success", seen, added, updated)
    except Exception as exc:
        logger.exception("Legal source monitor failed for %s", source.name)
        db.rollback()
        run.status = "failed"
        run.items_seen = seen
        run.items_added = added
        run.items_updated = updated
        run.error_message = str(exc)
        run.finished_at = datetime.now(timezone.utc)
        db.add(run)
        db.commit()
        record_run_log(
            db,
            "legal_monitor",
            "failed",
            str(exc),
            related_table="legal_sources",
            related_id=source.id,
            details={"source": source.name, "parser": source.parser_name},
        )
        return LegalRunResult(source.id, "failed", seen, added, updated, str(exc))


def run_enabled_sources(
    db: Session,
    parser_name: str | None = None,
    days_back: int = 7,
    data_dir: Path | None = None,
    run_llm: bool = True,
) -> list[LegalRunResult]:
    end_date = date.today()
    start_date = end_date - timedelta(days=days_back)
    query = db.query(LegalSource).filter(LegalSource.enabled.is_(True))
    if parser_name:
        query = query.filter(LegalSource.parser_name == parser_name)
    results: list[LegalRunResult] = []
    for source in query.order_by(LegalSource.name).all():
        results.append(
            run_source_monitor(
                db,
                source,
                start_date=start_date,
                end_date=end_date,
                data_dir=data_dir,
                run_llm=run_llm,
            )
        )
    return results


def build_parser(source: LegalSource) -> LegalParser:
    if source.parser_name == "federal_register":
        from app.parsers.federal_register import FederalRegisterParser

        return FederalRegisterParser(source)
    if source.parser_name == "ecfr":
        from app.parsers.ecfr import ECFRParser

        return ECFRParser(source)
    if source.parser_name == "eurlex":
        from app.parsers.eurlex import EURLexParser

        return EURLexParser(source)
    if source.parser_name == "eu_trade":
        from app.parsers.eu_trade import EUTradeParser

        return EUTradeParser(source)
    raise ValueError(f"Unknown parser: {source.parser_name}")


def _write_legal_files(
    data_dir: Path,
    source: LegalSource,
    item: ParsedLegalItem,
    content_hash: str,
    markdown: str | None,
) -> tuple[Path, Path | None]:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    source_slug = _slug(f"{source.jurisdiction}-{source.authority}-{source.parser_name}")
    raw_dir = data_dir / "legal" / "raw" / day / source_slug
    md_dir = data_dir / "legal" / "markdown" / day / source_slug
    raw_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{item.document_key[:16]}_{content_hash[:12]}"
    raw_path = raw_dir / f"{stem}.json"
    markdown_path = md_dir / f"{stem}.md" if markdown is not None else None
    raw_payload = {
        "metadata": item.raw_metadata,
        "raw_content": item.raw_content,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    raw_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if markdown_path is not None:
        markdown_path.write_text(markdown, encoding="utf-8")
    return raw_path, markdown_path


def _add_legal_event(event_db: Session, event_type: str, severity: str, document: LegalDocument, description: str) -> None:
    event_db.add(
        ChangeEvent(
            event_type=event_type,
            severity=severity,
            title=document.title,
            description=description,
            related_table="legal_documents",
            related_id=document.id,
            source=f"{document.jurisdiction}/{document.authority}",
            event_date=datetime.now(timezone.utc),
            metadata_json={
                "document_key": document.document_key,
                "official_url": document.official_url,
                "markdown_path": document.markdown_path,
            },
        )
    )


def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", value).strip("_").lower() or "source"


def recent_high_critical_analyses(db: Session, limit: int = 10):
    from app.models.llm import LLMAnalysis

    return (
        db.query(LLMAnalysis)
        .filter(LLMAnalysis.importance_level.in_(["high", "critical"]))
        .order_by(desc(LLMAnalysis.created_at))
        .limit(limit)
        .all()
    )
