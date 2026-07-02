from __future__ import annotations

from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.change_event import ChangeEvent
from app.models.legal import LegalDocument, LegalFetchRun, LegalSource
from app.models.llm import LLMAnalysis
from app.models.system import AppRunLog
from app.services.regulatory_analysis import REGULATORY_INTEREST_PROMPT_VERSION
from app.services.regulatory_monitor import REGULATORY_COLLECTION


router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    today = date.today()
    start = datetime.combine(today, time.min, tzinfo=timezone.utc)
    end = datetime.combine(today, time.max, tzinfo=timezone.utc)
    important = (
        db.query(LLMAnalysis)
        .filter(LLMAnalysis.importance_level.in_(["high", "critical"]))
        .filter(LLMAnalysis.is_usable.is_(True))
        .filter(LLMAnalysis.prompt_version == REGULATORY_INTEREST_PROMPT_VERSION)
        .order_by(desc(LLMAnalysis.created_at))
        .limit(50)
        .all()
    )
    document_ids = [item.target_id for item in important if item.target_type == "legal_document"]
    documents = {
        doc.id: doc
        for doc in db.query(LegalDocument)
        .filter(
            LegalDocument.id.in_(document_ids),
            LegalDocument.collection == REGULATORY_COLLECTION,
        )
        .all()
    } if document_ids else {}
    important = [item for item in important if item.target_id in documents][:10]
    settings = get_settings()
    data_dir = settings.resolved_data_dir()
    context = {
        "request": request,
        "today_added_docs": _event_count(db, "regulatory_item_added", start, end),
        "today_updated_docs": _event_count(db, "regulatory_item_updated", start, end)
        + _event_count(db, "regulatory_enforcement_updated", start, end),
        "important_analyses": important,
        "documents": documents,
        "recent_events": db.query(ChangeEvent).order_by(desc(ChangeEvent.created_at)).limit(12).all(),
        "recent_run_logs": db.query(AppRunLog).order_by(desc(AppRunLog.created_at)).limit(8).all(),
        "recent_failures": (
            db.query(AppRunLog)
            .filter(AppRunLog.status != "success")
            .order_by(desc(AppRunLog.created_at))
            .limit(6)
            .all()
        ),
        "sources": (
            db.query(LegalSource)
            .filter(LegalSource.collection == REGULATORY_COLLECTION)
            .order_by(LegalSource.name)
            .all()
        ),
        "last_fetch_run": db.query(LegalFetchRun).order_by(desc(LegalFetchRun.started_at)).first(),
        "legal_doc_count": (
            db.query(func.count(LegalDocument.id))
            .filter(LegalDocument.collection == REGULATORY_COLLECTION)
            .scalar()
            or 0
        ),
        "system_paths": {
            "数据库": settings.database_url,
            "数据目录": str(data_dir),
            "监管 Markdown": str(data_dir / "regulatory" / "markdown"),
            "日志": str(data_dir / "logs"),
        },
        "notice": request.query_params.get("notice"),
        "error": request.query_params.get("error"),
    }
    return request.app.state.templates.TemplateResponse(
        request=request, name="home.html", context=context
    )


def _event_count(db: Session, event_type: str, start: datetime, end: datetime) -> int:
    return (
        db.query(func.count(ChangeEvent.id))
        .filter(
            ChangeEvent.event_type == event_type,
            ChangeEvent.created_at >= start,
            ChangeEvent.created_at <= end,
        )
        .scalar()
        or 0
    )
