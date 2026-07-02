from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.llm.base import parse_llm_json
from app.models.legal import LegalDocument, RegulatoryInterest, RegulatoryInterestMatch
from app.models.llm import LLMAnalysis
from app.services.normalization import stable_json_hash
from app.services.run_log import record_run_log

logger = logging.getLogger(__name__)

REGULATORY_INTEREST_PROMPT_VERSION = "regulatory_interest_title_v2"
IMPORTANCE_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "unknown": 0}


@dataclass(slots=True)
class RegulatoryAnalysisResult:
    provider: str
    model: str
    raw_output: str
    parsed_json: dict[str, Any] | None


class RegulatoryAnalysisProvider(Protocol):
    provider: str
    model: str

    def analyze_document(
        self,
        document: LegalDocument,
        interests: list[RegulatoryInterest],
    ) -> RegulatoryAnalysisResult:
        ...


class OllamaRegulatoryAnalysisProvider:
    provider = "ollama"

    def __init__(self, base_url: str | None = None, model: str | None = None):
        settings = get_settings()
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.temperature = 0
        self.timeout = settings.llm_timeout_seconds
        self.max_tokens = settings.llm_max_tokens

    def analyze_document(
        self,
        document: LegalDocument,
        interests: list[RegulatoryInterest],
    ) -> RegulatoryAnalysisResult:
        schema = _interest_schema(interests)
        payload = _interest_payload(document, interests)
        system_prompt = _interest_system_prompt()
        user_prompt = json.dumps(payload, ensure_ascii=False)
        request_payload = {
            "model": self.model,
            "stream": False,
            "format": schema,
            "think": False,
            "keep_alive": "10m",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {"temperature": self.temperature, "num_predict": self.max_tokens},
        }
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            response = client.post(f"{self.base_url}/api/chat", json=request_payload)
            response.raise_for_status()
            data = response.json()
        raw = data.get("message", {}).get("content") or data.get("response") or ""
        return RegulatoryAnalysisResult(
            provider=self.provider,
            model=self.model,
            raw_output=raw,
            parsed_json=parse_llm_json(raw),
        )


def seed_default_regulatory_interests(db: Session) -> None:
    if db.query(RegulatoryInterest).count():
        return
    db.add_all(
        [
            RegulatoryInterest(
                name="出口管制与制裁监管更新",
                description=(
                    "关注美国、欧盟与其他主要司法辖区关于出口管制、制裁、实体清单、"
                    "许可政策、执法处罚、规避风险和合规指引的监管动态。"
                ),
                include_examples_json=[
                    "BIS Entity List",
                    "OFAC SDN",
                    "sanctions evasion",
                    "export control enforcement",
                    "license requirements",
                    "Russia sanctions",
                    "China export controls",
                ],
                exclude_examples_json=[
                    "纯外交会见且无监管措施",
                    "普通市场新闻",
                    "不涉及贸易、制裁或出口管制的政策新闻",
                ],
                priority="high",
                match_threshold=0.72,
            ),
            RegulatoryInterest(
                name="中美/中欧贸易与技术管制",
                description=(
                    "关注中国与美国、欧盟之间围绕关税、反倾销、补贴调查、WTO、"
                    "半导体、先进计算、关键技术、医疗器械采购和贸易救济的监管动态。"
                ),
                include_examples_json=[
                    "China",
                    "PRC",
                    "EU-China trade",
                    "semiconductor export controls",
                    "anti-dumping",
                    "WTO dispute",
                    "public procurement restrictions",
                ],
                exclude_examples_json=[
                    "与中国、美国或欧盟无直接关系的单一国家国内新闻",
                    "仅提到国家名称但没有贸易或技术监管措施",
                ],
                priority="medium",
                match_threshold=0.75,
            ),
        ]
    )
    db.commit()


def analyze_regulatory_document(
    db: Session,
    document: LegalDocument,
    provider: RegulatoryAnalysisProvider | None = None,
) -> LLMAnalysis:
    seed_default_regulatory_interests(db)
    interests = _enabled_interests(db)
    llm_provider = provider or OllamaRegulatoryAnalysisProvider()
    input_hash = stable_json_hash(
        {
            "document_id": document.id,
            "content_hash": document.content_hash,
            "interests": [_interest_cache_payload(item) for item in interests],
            "prompt_version": REGULATORY_INTEREST_PROMPT_VERSION,
        }
    )
    if getattr(document, "content_status", "ready") != "ready":
        return _save_skipped_analysis(db, document, llm_provider, input_hash)

    status = "success"
    is_usable = True
    error_message = None
    raw_output = ""
    parsed: dict[str, Any] | None = None
    try:
        result = llm_provider.analyze_document(document, interests)
        raw_output = result.raw_output
        parsed = result.parsed_json
    except Exception as exc:
        logger.exception("Regulatory interest analysis failed for document %s", document.id)
        status = "failed"
        is_usable = False
        error_message = str(exc)
        raw_output = f"LLM call failed: {exc}"

    if status == "success" and parsed is None:
        status = "invalid_json"
        is_usable = False
        error_message = "LLM 输出不是可解析 JSON。"

    normalized = _normalize_interest_response(parsed or {}, interests)
    aggregate = _aggregate_analysis(normalized)
    analysis = LLMAnalysis(
        target_type="legal_document",
        target_id=document.id,
        provider=getattr(llm_provider, "provider", "unknown"),
        model=getattr(llm_provider, "model", "unknown"),
        prompt_version=REGULATORY_INTEREST_PROMPT_VERSION,
        input_hash=input_hash,
        target_content_hash=document.content_hash,
        status=status,
        is_usable=is_usable,
        error_message=error_message,
        raw_output=raw_output,
        parsed_json=parsed,
        summary_cn=_clean_llm_text((parsed or {}).get("summary_cn")) if parsed else None,
        importance_level=aggregate["importance_level"],
        importance_score=aggregate["importance_score"],
        reason_cn=aggregate["reason_cn"],
        recommended_action_cn=(
            _clean_llm_text((parsed or {}).get("recommended_action_cn")) if parsed else None
        ),
    )
    db.add(analysis)
    _upsert_interest_matches(
        db,
        document,
        interests,
        normalized,
        provider=getattr(llm_provider, "provider", "unknown"),
        model=getattr(llm_provider, "model", "unknown"),
        input_hash=input_hash,
        status=status,
        error_message=error_message,
        raw_output=raw_output,
        parsed=parsed,
    )
    db.commit()
    db.refresh(analysis)
    if not is_usable:
        record_run_log(
            db,
            "regulatory_llm_analysis",
            status,
            error_message or "Regulatory LLM analysis is not usable.",
            related_table="legal_documents",
            related_id=document.id,
            path=document.markdown_path,
            details={"title": document.title, "provider": analysis.provider, "model": analysis.model},
        )
    return analysis


def latest_regulatory_analysis_for_document(
    db: Session,
    document: LegalDocument,
) -> LLMAnalysis | None:
    return (
        db.query(LLMAnalysis)
        .filter(
            LLMAnalysis.target_type == "legal_document",
            LLMAnalysis.target_id == document.id,
            LLMAnalysis.target_content_hash == document.content_hash,
            LLMAnalysis.prompt_version == REGULATORY_INTEREST_PROMPT_VERSION,
            LLMAnalysis.is_usable.is_(True),
        )
        .order_by(desc(LLMAnalysis.created_at))
        .first()
    )


def latest_interest_matches_for_document(
    db: Session,
    document: LegalDocument,
) -> list[RegulatoryInterestMatch]:
    return (
        db.query(RegulatoryInterestMatch)
        .filter(
            RegulatoryInterestMatch.document_id == document.id,
            RegulatoryInterestMatch.target_content_hash == document.content_hash,
        )
        .order_by(desc(RegulatoryInterestMatch.score))
        .all()
    )


def _save_skipped_analysis(
    db: Session,
    document: LegalDocument,
    provider: RegulatoryAnalysisProvider,
    input_hash: str,
) -> LLMAnalysis:
    analysis = LLMAnalysis(
        target_type="legal_document",
        target_id=document.id,
        provider=getattr(provider, "provider", "unknown"),
        model=getattr(provider, "model", "unknown"),
        prompt_version=REGULATORY_INTEREST_PROMPT_VERSION,
        input_hash=input_hash,
        target_content_hash=document.content_hash,
        status="skipped",
        is_usable=False,
        error_message=document.content_error or "正文不可用，跳过监管动态分析。",
        raw_output=None,
        parsed_json=None,
        summary_cn=None,
        importance_level="unknown",
        importance_score=None,
        reason_cn="正文不可用，需要人工复核。",
        recommended_action_cn="人工复核原文。",
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return analysis


def _enabled_interests(db: Session) -> list[RegulatoryInterest]:
    return (
        db.query(RegulatoryInterest)
        .filter(RegulatoryInterest.enabled.is_(True))
        .order_by(
            RegulatoryInterest.priority.desc(),
            RegulatoryInterest.name,
        )
        .all()
    )


def _interest_payload(
    document: LegalDocument,
    interests: list[RegulatoryInterest],
) -> dict[str, Any]:
    return {
        "prompt_version": REGULATORY_INTEREST_PROMPT_VERSION,
        "article": {
            "title": document.title,
            "source": f"{document.jurisdiction}/{document.authority}",
            "official_url": document.official_url,
            "published_date": document.published_date_iso or document.published_date,
            "source_tags": document.source_tags_json or {},
            "normalized_tags": document.normalized_tags_json or [],
            "abstract": document.abstract or "",
        },
        "interests": [_interest_cache_payload(item) for item in interests],
    }


def _interest_cache_payload(interest: RegulatoryInterest) -> dict[str, Any]:
    return {
        "id": interest.id,
        "name": interest.name,
        "description": interest.description,
        "include_examples": interest.include_examples_json or [],
        "exclude_examples": interest.exclude_examples_json or [],
        "priority": interest.priority,
        "match_threshold": interest.match_threshold,
    }


def _interest_system_prompt() -> str:
    return """
你是出口管制、制裁与贸易监管动态分析助手。请只基于文章标题、来源、发布日期、摘要和标签，
判断文章与每个用户兴趣主题的相关性与重要性。不要猜测正文细节；标题和标签不足以支持直接、
实质关系时，必须降低分数或判为 none。保留不确定性，不能输出法律意见。
只返回 JSON，不要输出 Markdown 或额外说明。
""".strip()


def _interest_schema(interests: list[RegulatoryInterest]) -> dict[str, Any]:
    topic_ids = [item.id for item in interests] or [""]
    return {
        "type": "object",
        "properties": {
            "summary_cn": {"type": "string"},
            "recommended_action_cn": {"type": "string"},
            "topic_matches": {
                "type": "array",
                "minItems": len(interests),
                "maxItems": len(interests),
                "items": {
                    "type": "object",
                    "properties": {
                        "topic_id": {"type": "string", "enum": topic_ids},
                        "score": {"type": "number", "minimum": 0, "maximum": 1},
                        "relation": {"type": "string", "enum": ["core", "secondary", "none"]},
                        "importance": {
                            "type": "string",
                            "enum": ["critical", "high", "medium", "low"],
                        },
                        "reason": {"type": "string", "maxLength": 160},
                    },
                    "required": ["topic_id", "score", "relation", "importance", "reason"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["summary_cn", "recommended_action_cn", "topic_matches"],
        "additionalProperties": False,
    }


def _normalize_interest_response(
    parsed: dict[str, Any],
    interests: list[RegulatoryInterest],
) -> list[dict[str, Any]]:
    raw_items = parsed.get("topic_matches") if isinstance(parsed, dict) else []
    by_id = {
        str(item.get("topic_id")): item
        for item in raw_items or []
        if isinstance(item, dict) and item.get("topic_id")
    }
    normalized: list[dict[str, Any]] = []
    for interest in interests:
        item = by_id.get(interest.id, {})
        score = _clamp_score(item.get("score", 0))
        relation = item.get("relation")
        if relation not in {"core", "secondary", "none"}:
            relation = "core" if score >= 0.75 else "secondary" if score >= 0.55 else "none"
        importance = _importance(item.get("importance"))
        is_match = score >= interest.match_threshold and relation != "none"
        normalized.append(
            {
                "topic_id": interest.id,
                "is_match": is_match,
                "score": score,
                "relation": relation,
                "importance": importance,
                "include_in_briefing": is_match,
                "reason": _clean_llm_text(item.get("reason"), "模型未提供判断理由")[:240],
            }
        )
    return normalized


def _upsert_interest_matches(
    db: Session,
    document: LegalDocument,
    interests: list[RegulatoryInterest],
    normalized: list[dict[str, Any]],
    *,
    provider: str,
    model: str,
    input_hash: str,
    status: str,
    error_message: str | None,
    raw_output: str,
    parsed: dict[str, Any] | None,
) -> None:
    interest_by_id = {item.id: item for item in interests}
    for item in normalized:
        interest = interest_by_id.get(item["topic_id"])
        if not interest:
            continue
        existing = db.execute(
            select(RegulatoryInterestMatch).where(
                RegulatoryInterestMatch.document_id == document.id,
                RegulatoryInterestMatch.interest_id == interest.id,
            )
        ).scalars().first()
        payload = {
            "is_match": item["is_match"],
            "score": item["score"],
            "relation": item["relation"],
            "importance": item["importance"],
            "include_in_briefing": item["include_in_briefing"],
            "reason": item["reason"],
            "provider": provider,
            "model": model,
            "prompt_version": REGULATORY_INTEREST_PROMPT_VERSION,
            "input_hash": input_hash,
            "target_content_hash": document.content_hash,
            "status": status,
            "error_message": error_message,
            "raw_output": raw_output,
            "parsed_json": parsed,
        }
        if existing:
            for key, value in payload.items():
                setattr(existing, key, value)
        else:
            db.add(
                RegulatoryInterestMatch(
                    document_id=document.id,
                    interest_id=interest.id,
                    **payload,
                )
            )


def _aggregate_analysis(items: list[dict[str, Any]]) -> dict[str, Any]:
    if not items:
        return {
            "importance_level": "unknown",
            "importance_score": None,
            "reason_cn": "没有启用的兴趣主题。",
        }
    ranked = sorted(
        items,
        key=lambda item: (IMPORTANCE_RANK.get(item["importance"], 0), item["score"]),
        reverse=True,
    )
    top = ranked[0]
    return {
        "importance_level": top["importance"],
        "importance_score": top["score"],
        "reason_cn": top["reason"],
    }


def _clean_llm_text(value: Any, fallback: str | None = None) -> str:
    text = str(value or "").strip()
    if not text:
        return fallback or ""
    if not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in text):
        return fallback or ""
    return text


def _clamp_score(value: Any) -> float:
    try:
        return round(min(1.0, max(0.0, float(value))), 4)
    except (TypeError, ValueError):
        return 0.0


def _importance(value: Any) -> str:
    normalized = str(value or "low").lower()
    return normalized if normalized in {"critical", "high", "medium", "low"} else "low"
