from datetime import date, datetime, timezone

from app.models.change_event import ChangeEvent
from app.models.legal import LegalDocument, LegalSource
from app.models.llm import LLMAnalysis
from app.services.briefing_service import generate_daily_briefing


def test_briefing_markdown_generation(db_session, tmp_path):
    source = LegalSource(
        jurisdiction="US",
        authority="Federal Register",
        name="FR",
        source_type="api",
        base_url="https://example.test",
        enabled=True,
        fetch_interval_minutes=1440,
        parser_name="fake",
        keywords_json=[],
    )
    db_session.add(source)
    db_session.flush()
    document = LegalDocument(
        source_id=source.id,
        jurisdiction="US",
        authority="Federal Register",
        document_key="doc",
        title="Entity List Update",
        document_type="notice",
        official_url="https://example.test/doc",
        markdown_path=str(tmp_path / "doc.md"),
        content_text="content",
        content_hash="hash",
    )
    db_session.add(document)
    db_session.flush()
    db_session.add(
        ChangeEvent(
            event_type="regulatory_item_added",
            severity="high",
            title=document.title,
            description="new",
            related_table="legal_documents",
            related_id=document.id,
            source="US/Federal Register",
            event_date=datetime.now(timezone.utc),
        )
    )
    db_session.add(
        LLMAnalysis(
            target_type="legal_document",
            target_id=document.id,
            provider="fake",
            model="fake",
            prompt_version="v1",
            input_hash="input",
            target_content_hash=document.content_hash,
            status="success",
            is_usable=True,
            raw_output="{}",
            parsed_json={},
            summary_cn="新增实体清单更新。",
            importance_level="high",
            importance_score=0.9,
            reason_cn="涉及实体清单。",
            recommended_action_cn="复核相关交易。",
        )
    )
    db_session.commit()

    briefing = generate_daily_briefing(db_session, target_date=date.today(), data_dir=tmp_path)

    assert "监管动态监控简报" in briefing.content_markdown
    assert briefing.status == "success"
    assert "Entity List Update" in briefing.content_markdown
    assert "新增实体清单更新" in briefing.content_markdown
