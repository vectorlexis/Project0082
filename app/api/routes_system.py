from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.system import AppRunLog


router = APIRouter()


def templates(request: Request):
    return request.app.state.templates


@router.get("/system/logs", response_class=HTMLResponse)
def system_logs(request: Request, db: Session = Depends(get_db)):
    settings = get_settings()
    data_dir = settings.resolved_data_dir()
    logs = db.query(AppRunLog).order_by(desc(AppRunLog.created_at)).limit(200).all()
    paths = {
        "数据库": settings.database_url,
        "数据目录": str(data_dir),
        "监管原始归档": str(data_dir / "regulatory" / "raw"),
        "监管 Markdown 归档": str(data_dir / "regulatory" / "markdown"),
        "监管报告": str(data_dir / "regulatory" / "reports"),
        "日志目录": str(data_dir / "logs"),
        "数据库备份目录": str(data_dir / "backups"),
    }
    return templates(request).TemplateResponse(
        request=request,
        name="system_logs.html",
        context={"request": request, "logs": logs, "paths": paths},
    )
