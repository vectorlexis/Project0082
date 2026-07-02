from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.models.system import AppRunLog

logger = logging.getLogger(__name__)


def record_run_log(
    db: Session,
    component: str,
    status: str,
    message: str,
    *,
    related_table: str | None = None,
    related_id: str | None = None,
    path: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    try:
        db.add(
            AppRunLog(
                component=component,
                status=status,
                message=message,
                related_table=related_table,
                related_id=related_id,
                path=path,
                details_json=details,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to persist app run log")
