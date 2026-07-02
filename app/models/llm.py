from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import utcnow, uuid_str


class LLMAnalysis(Base):
    __tablename__ = "llm_analyses"
    __table_args__ = (Index("ix_llm_target", "target_type", "target_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    target_type: Mapped[str] = mapped_column(String(64), index=True)
    target_id: Mapped[str] = mapped_column(String(36), index=True)
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(255))
    prompt_version: Mapped[str] = mapped_column(String(64), default="legal_importance_v1")
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    target_content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="success", index=True)
    is_usable: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    raw_output: Mapped[str | None] = mapped_column(Text)
    parsed_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    summary_cn: Mapped[str | None] = mapped_column(Text)
    importance_level: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    importance_score: Mapped[float | None] = mapped_column()
    reason_cn: Mapped[str | None] = mapped_column(Text)
    recommended_action_cn: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
