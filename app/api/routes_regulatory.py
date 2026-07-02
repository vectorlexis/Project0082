from __future__ import annotations

import re
from dataclasses import asdict
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.legal import (
    LegalDocument,
    LegalDocumentVersion,
    LegalSource,
    RegulatoryInterest,
    RegulatoryInterestMatch,
)
from app.models.llm import LLMAnalysis
from app.services.regulatory_analysis import (
    REGULATORY_INTEREST_PROMPT_VERSION,
    analyze_regulatory_document,
    latest_regulatory_analysis_for_document,
    seed_default_regulatory_interests,
)
from app.services.regulatory_monitor import (
    LEGACY_COLLECTION,
    REGULATORY_COLLECTION,
    REGULATORY_SOURCE_NAMES,
    run_enabled_regulatory_sources,
    seed_default_regulatory_sources,
)


router = APIRouter()


def templates(request: Request):
    return request.app.state.templates


@router.post("/regulatory/run/{source_name}")
def run_regulatory_monitor(
    source_name: str,
    request: Request,
    db: Session = Depends(get_db),
):
    if source_name not in {*REGULATORY_SOURCE_NAMES, "all"}:
        raise HTTPException(status_code=400, detail="Unknown regulatory source")
    results = run_enabled_regulatory_sources(
        db,
        source_name=None if source_name == "all" else source_name,
    )
    if _wants_html(request):
        message = _monitor_message(source_name, [asdict(result) for result in results])
        return RedirectResponse(url=f"/?notice={quote_plus(message)}", status_code=303)
    return {"results": [asdict(result) for result in results]}


@router.post("/regulatory/analyze/retry")
def retry_regulatory_analysis(
    request: Request,
    limit: int = 20,
    db: Session = Depends(get_db),
):
    seed_default_regulatory_interests(db)
    documents = (
        db.query(LegalDocument)
        .filter(
            LegalDocument.collection == REGULATORY_COLLECTION,
            LegalDocument.content_status == "ready",
        )
        .order_by(desc(LegalDocument.updated_at))
        .limit(min(max(limit, 1), 200))
        .all()
    )
    retried = usable = failed = 0
    for document in documents:
        if latest_regulatory_analysis_for_document(db, document):
            continue
        retried += 1
        analysis = analyze_regulatory_document(db, document)
        if analysis.is_usable:
            usable += 1
        else:
            failed += 1
    payload = {"status": "success", "retried": retried, "usable": usable, "failed": failed}
    if _wants_html(request):
        message = f"监管动态分析重试完成：重试 {retried} 条，可用 {usable} 条，失败 {failed} 条。"
        return RedirectResponse(url=f"/?notice={quote_plus(message)}", status_code=303)
    return payload


@router.get("/regulatory/dynamics", response_class=HTMLResponse)
def regulatory_dynamics_page(
    request: Request,
    source: str | None = None,
    tag: str | None = None,
    importance: str | None = None,
    relevance: str | None = None,
    date: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 30,
    db: Session = Depends(get_db),
):
    seed_default_regulatory_sources(db)
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    query = db.query(LegalDocument).filter(LegalDocument.collection == REGULATORY_COLLECTION)
    if status:
        query = query.filter(LegalDocument.content_status == status)
    if date:
        query = query.filter(LegalDocument.published_date_iso == date)
    if source:
        source_ids = [
            item.id
            for item in db.query(LegalSource)
            .filter(
                LegalSource.collection == REGULATORY_COLLECTION,
                LegalSource.parser_name == _source_to_parser_name(source),
            )
            .all()
        ]
        query = query.filter(LegalDocument.source_id.in_(source_ids or [""]))
    documents = query.order_by(
        desc(LegalDocument.published_date_iso),
        desc(LegalDocument.updated_at),
    ).limit(1500).all()
    analyses = _latest_analysis_by_document(db, documents)
    matches = _matches_by_document(db, documents)
    filtered = [
        document
        for document in documents
        if _document_matches_filters(
            document,
            analyses.get(document.id),
            matches.get(document.id, []),
            tag=tag,
            importance=importance,
            relevance=relevance,
        )
    ]
    total = len(filtered)
    page_docs = filtered[(page - 1) * page_size : page * page_size]
    return templates(request).TemplateResponse(
        request=request,
        name="regulatory_dynamics.html",
        context={
            "request": request,
            "documents": page_docs,
            "analyses": analyses,
            "matches_by_doc": matches,
            "source": source or "",
            "tag": tag or "",
            "importance": importance or "",
            "relevance": relevance or "",
            "date": date or "",
            "status": status or "",
            "total": total,
            "page": page,
            "pages": (total + page_size - 1) // page_size,
            "source_options": ["bis", "ofac", "eu_trade"],
            "tag_options": _popular_tags(documents),
        },
    )


@router.get("/regulatory/dynamics/{document_id}", response_class=HTMLResponse)
def regulatory_detail(request: Request, document_id: str, db: Session = Depends(get_db)):
    document = (
        db.query(LegalDocument)
        .options(selectinload(LegalDocument.versions))
        .filter(LegalDocument.id == document_id)
        .first()
    )
    if not document:
        raise HTTPException(status_code=404, detail="Regulatory item not found")
    analysis = _latest_analysis_by_document(db, [document]).get(document.id)
    matches = (
        db.query(RegulatoryInterestMatch)
        .options(selectinload(RegulatoryInterestMatch.interest))
        .filter(
            RegulatoryInterestMatch.document_id == document.id,
            RegulatoryInterestMatch.target_content_hash == document.content_hash,
            RegulatoryInterestMatch.prompt_version == REGULATORY_INTEREST_PROMPT_VERSION,
        )
        .order_by(desc(RegulatoryInterestMatch.score))
        .all()
    )
    preview = (document.content_text or document.abstract or "")[:5000]
    return templates(request).TemplateResponse(
        request=request,
        name="regulatory_detail.html",
        context={
            "request": request,
            "document": document,
            "analysis": analysis,
            "matches": matches,
            "preview": preview,
        },
    )


@router.get("/regulatory/dynamics/{document_id}/markdown")
def regulatory_markdown(document_id: str, db: Session = Depends(get_db)):
    document = db.query(LegalDocument).filter(LegalDocument.id == document_id).first()
    if not document or not document.markdown_path:
        raise HTTPException(status_code=404, detail="Markdown archive not found")
    return FileResponse(document.markdown_path, media_type="text/markdown", filename="archive.md")


@router.get("/regulatory/history", response_class=HTMLResponse)
def regulatory_history(
    request: Request,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    raise HTTPException(status_code=404, detail="历史法律归档未保留在本拆分项目中")


@router.get("/regulatory/interests", response_class=HTMLResponse)
def regulatory_interests_page(request: Request, db: Session = Depends(get_db)):
    seed_default_regulatory_interests(db)
    interests = (
        db.query(RegulatoryInterest)
        .order_by(RegulatoryInterest.enabled.desc(), RegulatoryInterest.priority, RegulatoryInterest.name)
        .all()
    )
    return templates(request).TemplateResponse(
        request=request,
        name="regulatory_interests.html",
        context={"request": request, "interests": interests},
    )


@router.post("/regulatory/interests")
def save_regulatory_interest(
    request: Request,
    interest_id: str = Form(""),
    action: str = Form("save"),
    name: str = Form(""),
    description: str = Form(""),
    include_examples: str = Form(""),
    exclude_examples: str = Form(""),
    priority: str = Form("medium"),
    match_threshold: float = Form(0.75),
    enabled: str | None = Form(None),
    db: Session = Depends(get_db),
):
    seed_default_regulatory_interests(db)
    interest = db.query(RegulatoryInterest).filter(RegulatoryInterest.id == interest_id).first() if interest_id else None
    if action == "delete" and interest:
        db.delete(interest)
        db.commit()
        return RedirectResponse(url="/regulatory/interests", status_code=303)
    if not name.strip() or not description.strip():
        raise HTTPException(status_code=400, detail="Interest name and description are required")
    if interest is None:
        interest = RegulatoryInterest(name=name.strip(), description=description.strip())
        db.add(interest)
    interest.name = name.strip()
    interest.description = description.strip()
    interest.include_examples_json = _split_examples(include_examples)
    interest.exclude_examples_json = _split_examples(exclude_examples)
    interest.priority = priority if priority in {"high", "medium", "low"} else "medium"
    interest.match_threshold = min(1.0, max(0.0, float(match_threshold)))
    interest.enabled = enabled in {"on", "true", "1", "yes"}
    db.commit()
    return RedirectResponse(url="/regulatory/interests", status_code=303)


def _wants_html(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    return "text/html" in accept and "application/json" not in accept


def _monitor_message(source_name: str, results: list[dict]) -> str:
    seen = sum(item.get("items_seen") or 0 for item in results)
    added = sum(item.get("items_added") or 0 for item in results)
    updated = sum(item.get("items_updated") or 0 for item in results)
    failed = [item for item in results if item.get("status") != "success"]
    label = "全部监管源" if source_name == "all" else source_name
    if failed:
        first_error = failed[0].get("error_message") or "请查看最近监控记录"
        return f"{label} 监控完成但有失败：看到 {seen} 条，新增 {added} 条，更新 {updated} 条。错误：{first_error}"
    return f"{label} 监控完成：看到 {seen} 条，新增 {added} 条，更新 {updated} 条。"


def _source_to_parser_name(source: str) -> str:
    return {"bis": "bis", "ofac": "ofac", "eu_trade": "eu_trade_news"}.get(source, source)


def _latest_analysis_by_document(
    db: Session,
    documents: list[LegalDocument],
) -> dict[str, LLMAnalysis]:
    if not documents:
        return {}
    ids = [item.id for item in documents]
    content_hash_by_id = {item.id: item.content_hash for item in documents}
    analyses = (
        db.query(LLMAnalysis)
        .filter(
            LLMAnalysis.target_type == "legal_document",
            LLMAnalysis.target_id.in_(ids),
            LLMAnalysis.prompt_version == REGULATORY_INTEREST_PROMPT_VERSION,
        )
        .order_by(desc(LLMAnalysis.created_at))
        .all()
    )
    result: dict[str, LLMAnalysis] = {}
    for analysis in analyses:
        if analysis.target_content_hash != content_hash_by_id.get(analysis.target_id):
            continue
        result.setdefault(analysis.target_id, analysis)
    return result


def _matches_by_document(
    db: Session,
    documents: list[LegalDocument],
) -> dict[str, list[RegulatoryInterestMatch]]:
    if not documents:
        return {}
    ids = [item.id for item in documents]
    content_hash_by_id = {item.id: item.content_hash for item in documents}
    matches = (
        db.query(RegulatoryInterestMatch)
        .options(selectinload(RegulatoryInterestMatch.interest))
        .filter(RegulatoryInterestMatch.document_id.in_(ids))
        .filter(RegulatoryInterestMatch.prompt_version == REGULATORY_INTEREST_PROMPT_VERSION)
        .order_by(desc(RegulatoryInterestMatch.score))
        .all()
    )
    result: dict[str, list[RegulatoryInterestMatch]] = {}
    for match in matches:
        if match.target_content_hash != content_hash_by_id.get(match.document_id):
            continue
        result.setdefault(match.document_id, []).append(match)
    return result


def _document_matches_filters(
    document: LegalDocument,
    analysis: LLMAnalysis | None,
    matches: list[RegulatoryInterestMatch],
    *,
    tag: str | None,
    importance: str | None,
    relevance: str | None,
) -> bool:
    if tag:
        tags = set(document.normalized_tags_json or [])
        raw_values = _flatten_tag_values(document.source_tags_json or {})
        if tag not in tags and tag not in raw_values:
            return False
    if importance:
        level = analysis.importance_level if analysis else _max_match_importance(matches)
        if level != importance:
            return False
    if relevance:
        is_matched = any(match.is_match for match in matches)
        if relevance == "matched" and not is_matched:
            return False
        if relevance == "unmatched" and is_matched:
            return False
    return True


def _max_match_importance(matches: list[RegulatoryInterestMatch]) -> str:
    rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    if not matches:
        return "unknown"
    return max((match.importance for match in matches), key=lambda value: rank.get(value, 0))


def _popular_tags(documents: list[LegalDocument], limit: int = 40) -> list[str]:
    counts: dict[str, int] = {}
    for document in documents:
        for tag in document.normalized_tags_json or []:
            counts[tag] = counts.get(tag, 0) + 1
    return [tag for tag, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]]


def _flatten_tag_values(payload: dict[str, object]) -> set[str]:
    values: set[str] = set()
    for value in payload.values():
        if isinstance(value, list):
            values.update(str(item) for item in value if item)
        elif value:
            values.add(str(value))
    return values


def _split_examples(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[\n,，;；]+", value or "") if part.strip()]
