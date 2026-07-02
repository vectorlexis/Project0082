from __future__ import annotations

import logging

from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.llm.base import LLMInput, LLMProvider
from app.llm.factory import get_llm_provider
from app.llm.prompts import LEGAL_IMPORTANCE_PROMPT_VERSION
from app.models.legal import LegalDocument
from app.models.llm import LLMAnalysis
from app.services.normalization import stable_json_hash
from app.services.run_log import record_run_log

logger = logging.getLogger(__name__)


def analyze_legal_document(
    db: Session,
    document: LegalDocument,
    provider: LLMProvider | None = None,
) -> LLMAnalysis:
    llm_provider = provider or get_llm_provider()
    if getattr(document, "content_status", "ready") != "ready":
        analysis = LLMAnalysis(
            target_type="legal_document",
            target_id=document.id,
            provider=getattr(llm_provider, "provider", "unknown"),
            model=getattr(llm_provider, "model", "unknown"),
            prompt_version=LEGAL_IMPORTANCE_PROMPT_VERSION,
            input_hash=stable_json_hash({"document_id": document.id, "content_hash": document.content_hash}),
            target_content_hash=document.content_hash,
            status="skipped",
            is_usable=False,
            error_message=document.content_error or "正文不可用，跳过 LLM。",
            raw_output=None,
            parsed_json=None,
            summary_cn=None,
            importance_level="unknown",
            importance_score=None,
            reason_cn="正文不可用，需要人工复核。",
            recommended_action_cn="人工复核原文链接或稍后重试抓取。",
        )
        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis
    input_payload = {
        "title": document.title,
        "source": f"{document.jurisdiction}/{document.authority}",
        "official_url": document.official_url,
        "local_archive_path": document.markdown_path,
        "content_hash": document.content_hash,
    }
    status = "success"
    is_usable = True
    error_message = None
    try:
        result = llm_provider.analyze_importance(
            LLMInput(
                title=document.title,
                source=f"{document.jurisdiction}/{document.authority}",
                official_url=document.official_url,
                local_archive_path=document.markdown_path,
                content=document.content_text or document.abstract or "",
            )
        )
    except Exception as exc:
        logger.exception("LLM analysis failed for document %s", document.id)
        status = "failed"
        is_usable = False
        error_message = str(exc)
        result = type("_Result", (), {})()
        result.provider = getattr(llm_provider, "provider", "unknown")
        result.model = getattr(llm_provider, "model", "unknown")
        result.raw_output = f"LLM call failed: {exc}"
        result.parsed_json = None
        result.summary_cn = None
        result.importance_level = "unknown"
        result.importance_score = None
        result.reason_cn = "LLM 调用失败，需要人工复核。"
        result.recommended_action_cn = "人工复核原文。"

    if status == "success" and result.parsed_json is None:
        status = "invalid_json"
        is_usable = False
        error_message = "LLM 输出不是可解析 JSON。"
    elif status == "success" and result.importance_level not in {"low", "medium", "high", "critical"}:
        status = "invalid_result"
        is_usable = False
        error_message = "LLM 输出缺少有效 importance_level。"

    analysis = LLMAnalysis(
        target_type="legal_document",
        target_id=document.id,
        provider=result.provider,
        model=result.model,
        prompt_version=LEGAL_IMPORTANCE_PROMPT_VERSION,
        input_hash=stable_json_hash(input_payload),
        target_content_hash=document.content_hash,
        status=status,
        is_usable=is_usable,
        error_message=error_message,
        raw_output=result.raw_output,
        parsed_json=result.parsed_json,
        summary_cn=result.summary_cn,
        importance_level=result.importance_level,
        importance_score=result.importance_score,
        reason_cn=result.reason_cn,
        recommended_action_cn=result.recommended_action_cn,
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    if not is_usable:
        record_run_log(
            db,
            "llm_analysis",
            status,
            error_message or "LLM analysis is not usable.",
            related_table="legal_documents",
            related_id=document.id,
            path=document.markdown_path,
            details={"title": document.title, "provider": analysis.provider, "model": analysis.model},
        )
    return analysis


def latest_usable_analysis_for_document(
    db: Session,
    document: LegalDocument,
) -> LLMAnalysis | None:
    if getattr(document, "content_status", "ready") != "ready":
        return None
    return (
        db.query(LLMAnalysis)
        .filter(
            LLMAnalysis.target_type == "legal_document",
            LLMAnalysis.target_id == document.id,
            LLMAnalysis.target_content_hash == document.content_hash,
            LLMAnalysis.is_usable.is_(True),
        )
        .order_by(desc(LLMAnalysis.created_at))
        .first()
    )
