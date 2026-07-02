from __future__ import annotations

from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.legal import LegalDocument
from app.services.llm_analysis_service import analyze_legal_document, latest_usable_analysis_for_document
from app.services.briefing_service import generate_daily_briefing


router = APIRouter()


def templates(request: Request):
    return request.app.state.templates


@router.post("/legal/run/{parser_name}")
def run_legal_monitor(
    parser_name: str,
    request: Request,
    db: Session = Depends(get_db),
):
    if parser_name not in {"federal_register", "ecfr", "eurlex", "eu_trade", "all"}:
        raise HTTPException(status_code=400, detail="Unknown parser")
    payload = {
        "status": "disabled",
        "message": "旧法律监控源已停用，请使用 /regulatory/run/{bis|ofac|eu_trade|all}。",
    }
    if _wants_html(request):
        message = "旧法律监控源已停用，请使用首页的监管动态监控按钮。"
        return RedirectResponse(url=f"/?notice={quote_plus(message)}", status_code=303)
    return payload


@router.post("/briefings/today")
def generate_today_briefing(request: Request, db: Session = Depends(get_db)):
    briefing = generate_daily_briefing(db)
    if _wants_html(request):
        message = f"今日简报已生成（{briefing.status}）：{briefing.markdown_path}"
        return RedirectResponse(url=f"/?notice={quote_plus(message)}", status_code=303)
    return {
        "status": briefing.status,
        "briefing_id": briefing.id,
        "markdown_path": briefing.markdown_path,
        "error_message": briefing.error_message,
    }


@router.post("/llm/retry-failed")
def retry_failed_llm(request: Request, limit: int = 5, db: Session = Depends(get_db)):
    retried = usable = failed = 0
    documents = (
        db.query(LegalDocument)
        .filter(LegalDocument.content_status == "ready")
        .order_by(LegalDocument.updated_at.desc())
        .limit(min(max(limit, 1), 200))
        .all()
    )
    for document in documents:
        if latest_usable_analysis_for_document(db, document):
            continue
        retried += 1
        analysis = analyze_legal_document(db, document)
        if analysis.is_usable:
            usable += 1
        else:
            failed += 1
    payload = {"status": "success", "retried": retried, "usable": usable, "failed": failed}
    if _wants_html(request):
        message = f"LLM 重试完成：重试 {retried} 条，可用 {usable} 条，失败 {failed} 条。"
        return RedirectResponse(url=f"/?notice={quote_plus(message)}", status_code=303)
    return payload


@router.get("/legal/documents", response_class=HTMLResponse)
def legal_documents_page(
    request: Request,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    target = "/regulatory/history"
    if status:
        target += f"?status={quote_plus(status)}"
    return RedirectResponse(url=target, status_code=303)


@router.get("/legal/documents/{document_id}", response_class=HTMLResponse)
def legal_detail(request: Request, document_id: str, db: Session = Depends(get_db)):
    document = (
        db.query(LegalDocument)
        .options(selectinload(LegalDocument.versions))
        .filter(LegalDocument.id == document_id)
        .first()
    )
    if not document:
        raise HTTPException(status_code=404, detail="Legal document not found")
    return RedirectResponse(url=f"/regulatory/dynamics/{document.id}", status_code=303)


@router.get("/legal/documents/{document_id}/markdown")
def legal_markdown(document_id: str, db: Session = Depends(get_db)):
    document = db.query(LegalDocument).filter(LegalDocument.id == document_id).first()
    if not document or not document.markdown_path:
        raise HTTPException(status_code=404, detail="Markdown archive not found")
    return FileResponse(document.markdown_path, media_type="text/markdown", filename="archive.md")


def _wants_html(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    return "text/html" in accept and "application/json" not in accept

