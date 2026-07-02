from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.briefing import Briefing
from app.models.change_event import ChangeEvent
from app.models.legal import LegalDocument
from app.models.llm import LLMAnalysis
from app.services.llm_analysis_service import latest_usable_analysis_for_document
from app.services.regulatory_analysis import analyze_regulatory_document
from app.services.run_log import record_run_log


def generate_daily_briefing(
    db: Session,
    target_date: date | None = None,
    data_dir: Path | None = None,
    retry_missing_llm: bool = True,
    llm_retry_limit: int = 3,
) -> Briefing:
    day = target_date or date.today()
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    end = datetime.combine(day, time.max, tzinfo=timezone.utc)
    events = (
        db.query(ChangeEvent)
        .filter(ChangeEvent.created_at >= start, ChangeEvent.created_at <= end)
        .filter(
            ChangeEvent.event_type.in_(
                [
                    "regulatory_item_added",
                    "regulatory_item_updated",
                    "regulatory_enforcement_updated",
                ]
            )
        )
        .order_by(desc(ChangeEvent.created_at))
        .all()
    )
    important: list[dict[str, Any]] = []
    other: list[dict[str, Any]] = []
    pending_review: list[dict[str, Any]] = []
    llm_retries_used = 0
    for event in events:
        doc = (
            db.query(LegalDocument)
            .filter(LegalDocument.id == event.related_id)
            .first()
            if event.related_id
            else None
        )
        analysis = latest_usable_analysis_for_document(db, doc) if doc else None
        if (
            doc
            and not analysis
            and retry_missing_llm
            and doc.content_status == "ready"
            and llm_retries_used < llm_retry_limit
        ):
            llm_retries_used += 1
            analysis = analyze_regulatory_document(db, doc)
            if not analysis.is_usable:
                analysis = None
        entry = {"event": event, "document": doc, "analysis": analysis}
        if not doc or not analysis:
            pending_review.append(entry)
        elif analysis.importance_level in ("high", "critical"):
            important.append(entry)
        else:
            other.append(entry)
    important.sort(key=lambda item: _importance_rank(item["analysis"]), reverse=True)
    status = "partial" if pending_review else "success"
    content = _render_markdown(day, important, other, pending_review, len(events))
    base_data_dir = data_dir or get_settings().resolved_data_dir()
    briefing_dir = base_data_dir / "briefings"
    briefing_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = briefing_dir / f"{day.isoformat()}.md"
    markdown_path.write_text(content, encoding="utf-8")

    briefing = Briefing(
        briefing_type="daily",
        title=f"监管动态监控简报：{day.isoformat()}",
        date=day,
        status=status,
        error_message=(
            f"{len(pending_review)} 条事项缺少可用 LLM 分析，需要人工复核。"
            if pending_review
            else None
        ),
        markdown_path=str(markdown_path),
        content_markdown=content,
        related_events_json=[
            {"event_id": event.id, "event_type": event.event_type, "related_id": event.related_id}
            for event in events
        ],
    )
    db.add(briefing)
    db.commit()
    db.refresh(briefing)
    if pending_review:
        record_run_log(
            db,
            "briefing",
            "partial",
            briefing.error_message or "Briefing generated with pending review items.",
            related_table="briefings",
            related_id=briefing.id,
            path=str(markdown_path),
            details={
                "pending_review_count": len(pending_review),
                "date": day.isoformat(),
                "llm_retries_used": llm_retries_used,
                "llm_retry_limit": llm_retry_limit,
            },
        )
    return briefing


def _latest_analyses_by_document(db: Session) -> dict[str, LLMAnalysis]:
    analyses = (
        db.query(LLMAnalysis)
        .filter(LLMAnalysis.target_type == "legal_document")
        .filter(LLMAnalysis.is_usable.is_(True))
        .order_by(desc(LLMAnalysis.created_at))
        .all()
    )
    result: dict[str, LLMAnalysis] = {}
    for analysis in analyses:
        result.setdefault(analysis.target_id, analysis)
    return result


def _render_markdown(
    day: date,
    important: list[dict[str, Any]],
    other: list[dict[str, Any]],
    pending_review: list[dict[str, Any]],
    total: int,
) -> str:
    all_items = important + other + pending_review
    updated = sum(
        1
        for item in all_items
        if item["event"].event_type in {"regulatory_item_updated", "regulatory_enforcement_updated"}
    )
    added = sum(1 for item in all_items if item["event"].event_type == "regulatory_item_added")
    lines = [
        f"# 监管动态监控简报：{day.isoformat()}",
        "",
        "## 今日概览",
        "",
        f"今日监控到 {total} 条监管动态，其中新增 {added} 条，更新 {updated} 条。重要等级 high/critical 的事项共 {len(important)} 条，待人工复核 {len(pending_review)} 条。",
        "",
        "## 重要事项",
        "",
    ]
    if not important:
        lines.append("今日未发现 high/critical 事项。")
        lines.append("")
    for index, item in enumerate(important, start=1):
        _append_entry(lines, index, item)
    lines.extend(["## 其他更新", ""])
    if not other:
        lines.append("无其他更新。")
        lines.append("")
    for index, item in enumerate(other, start=1):
        _append_entry(lines, index, item)
    lines.extend(["## 待人工复核", ""])
    if not pending_review:
        lines.append("无待人工复核事项。")
        lines.append("")
    for index, item in enumerate(pending_review, start=1):
        _append_entry(lines, index, item)
    return "\n".join(lines)


def _append_entry(lines: list[str], index: int, item: dict[str, Any]) -> None:
    event: ChangeEvent = item["event"]
    doc: LegalDocument | None = item["document"]
    analysis: LLMAnalysis | None = item["analysis"]
    lines.append(f"### {index}. {event.title}")
    lines.append("")
    lines.append(f"- 来源：{event.source or (doc.authority if doc else '')}")
    lines.append(f"- 发布时间：{doc.published_date if doc else ''}")
    lines.append(f"- 重要性：{analysis.importance_level if analysis else 'pending_review'}")
    lines.append(f"- 原文链接：{doc.official_url if doc else ''}")
    lines.append(f"- 本地归档：{doc.markdown_path if doc else ''}")
    lines.append(f"- LLM 摘要：{analysis.summary_cn if analysis else '缺少可用 LLM 分析'}")
    lines.append(f"- 重要性理由：{analysis.reason_cn if analysis else (doc.content_error if doc and doc.content_error else '需要人工复核')}")
    lines.append(f"- 建议动作：{analysis.recommended_action_cn if analysis else '人工复核原文和本地归档状态。'}")
    lines.append("")


def _importance_rank(analysis: LLMAnalysis | None) -> int:
    if not analysis:
        return 0
    return {"critical": 4, "high": 3, "medium": 2, "low": 1}.get(analysis.importance_level, 0)
