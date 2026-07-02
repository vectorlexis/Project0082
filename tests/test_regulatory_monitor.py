from fastapi.testclient import TestClient

from app.db.session import get_db
from app.main import app
from app.models.change_event import ChangeEvent
from app.models.legal import (
    LegalDocument,
    LegalDocumentVersion,
    LegalSource,
    RegulatoryInterest,
    RegulatoryInterestMatch,
)
from app.models.llm import LLMAnalysis
from app.services.regulatory_analysis import RegulatoryAnalysisResult, analyze_regulatory_document
from app.services.regulatory_analysis import _interest_payload
from app.services.regulatory_monitor import (
    BISRegulatoryParser,
    LEGACY_COLLECTION,
    REGULATORY_COLLECTION,
    RegulatoryItem,
    _extract_bis_links_from_html,
    normalize_tags,
    parse_bis_date,
    parse_eu_trade_date,
    parse_ofac_date,
    seed_default_regulatory_sources,
    upsert_regulatory_document,
)


def _source(parser_name: str = "ofac") -> LegalSource:
    return LegalSource(
        collection=REGULATORY_COLLECTION,
        jurisdiction="US",
        authority="OFAC",
        name="OFAC",
        source_type="html",
        base_url="https://ofac.treasury.gov",
        enabled=True,
        fetch_interval_minutes=1440,
        parser_name=parser_name,
        keywords_json=[],
    )


def _item(key: str = "reg-key", content: str = "important sanctions update") -> RegulatoryItem:
    body = (content + " ") * 80
    source_tags = {"source": "OFAC", "content_type": "recent_action", "category": "Sanctions List Updates"}
    return RegulatoryItem(
        document_key=key,
        title="Counter Terrorism Designations",
        source_code="ofac",
        document_type="recent_action",
        official_url="https://ofac.treasury.gov/recent-actions/20260618",
        published_date="June 18, 2026",
        published_date_iso="2026-06-18",
        source_tags=source_tags,
        normalized_tags=[],
        abstract="Sanctions List Updates",
        raw_metadata={"url": "https://ofac.treasury.gov/recent-actions/20260618"},
        raw_content=body,
        markdown=f"# Counter Terrorism Designations\n\n{body}",
        content_text=body,
    )


def test_regulatory_date_parsing_and_tag_normalization():
    source = _source()

    assert parse_bis_date("2026-06-17T15:15:00+00:00") == "2026-06-17"
    assert parse_ofac_date("June 18, 2026") == "2026-06-18"
    assert parse_eu_trade_date("20 September 2024") == "2024-09-20"

    tags = normalize_tags(
        "ofac",
        source,
        "2026-06-18",
        {"source": "OFAC", "content_type": "recent_action", "category": "Sanctions List Updates"},
    )

    assert "date:2026-06-18" in tags
    assert "source:ofac" in tags
    assert "category:sanctions_list_updates" in tags


def test_upsert_regulatory_document_generates_event_and_version(db_session, tmp_path):
    source = _source()
    db_session.add(source)
    db_session.commit()
    item = _item()
    item.normalized_tags = normalize_tags("ofac", source, item.published_date_iso, item.source_tags)

    status = upsert_regulatory_document(db_session, source, item, data_dir=tmp_path, run_llm=False)

    document = db_session.query(LegalDocument).one()
    assert status == "added"
    assert document.collection == REGULATORY_COLLECTION
    assert document.source_tags_json["category"] == "Sanctions List Updates"
    assert "date:2026-06-18" in document.normalized_tags_json
    assert "regulatory" in document.markdown_path
    assert db_session.query(ChangeEvent).filter_by(event_type="regulatory_item_added").count() == 1

    updated = _item(content="changed sanctions update")
    updated.normalized_tags = normalize_tags("ofac", source, updated.published_date_iso, updated.source_tags)
    status = upsert_regulatory_document(db_session, source, updated, data_dir=tmp_path, run_llm=False)

    assert status == "updated"
    assert db_session.query(LegalDocumentVersion).filter_by(document_id=document.id).count() == 2
    assert db_session.query(ChangeEvent).filter_by(event_type="regulatory_item_updated").count() == 1


def test_seed_moves_old_legal_sources_to_history(db_session):
    old_source = LegalSource(
        collection=REGULATORY_COLLECTION,
        jurisdiction="US",
        authority="Federal Register",
        name="FR",
        source_type="api",
        base_url="https://example.test",
        enabled=True,
        fetch_interval_minutes=1440,
        parser_name="federal_register",
        keywords_json=[],
    )
    db_session.add(old_source)
    db_session.flush()
    db_session.add(
        LegalDocument(
            source_id=old_source.id,
            collection=REGULATORY_COLLECTION,
            jurisdiction="US",
            authority="Federal Register",
            document_key="legacy",
            title="Legacy legal doc",
            document_type="notice",
            content_text="content",
            content_hash="hash",
        )
    )
    db_session.commit()

    seed_default_regulatory_sources(db_session)

    document = db_session.query(LegalDocument).filter_by(document_key="legacy").one()
    db_session.refresh(old_source)
    assert document.collection == LEGACY_COLLECTION
    assert old_source.enabled is False


def test_bis_regular_news_skips_external_links():
    source = LegalSource(
        collection=REGULATORY_COLLECTION,
        jurisdiction="US",
        authority="BIS",
        name="BIS",
        source_type="html",
        base_url="https://www.bis.gov",
        enabled=True,
        fetch_interval_minutes=1440,
        parser_name="bis",
        keywords_json=[],
    )
    parser = BISRegulatoryParser(source)

    item = parser._article_to_item(
        {
            "id": "1",
            "uuid": "uuid",
            "title": "External DOJ press release",
            "path": "/press-release/local-copy",
            "content_type": "press_release",
            "created": "2026-06-18T00:00:00+00:00",
            "published": "2026-06-18T00:00:00+00:00",
            "html": "",
            "summary": "summary",
            "topics": [],
            "learn_support_topics": [],
            "external_link": {"url": "https://www.justice.gov/example"},
            "country_tag": None,
            "pdf": None,
        }
    )

    assert item is None


def test_bis_enforcement_html_links_ignore_external_hosts():
    html = """
    <main>
      <a href="https://www.justice.gov/example">External DOJ action</a>
      <a href="/media/documents/order.pdf">BIS hosted order</a>
    </main>
    """

    links = _extract_bis_links_from_html(html, "https://www.bis.gov")

    assert [item["url"] for item in links] == ["https://www.bis.gov/media/documents/order.pdf"]


class FakeRegulatoryProvider:
    provider = "fake"
    model = "fake-model"

    def __init__(self, interest_id: str):
        self.interest_id = interest_id

    def analyze_document(self, document, interests):
        return RegulatoryAnalysisResult(
            provider=self.provider,
            model=self.model,
            raw_output=(
                '{"summary_cn":"摘要","recommended_action_cn":"复核",'
                f'"topic_matches":[{{"topic_id":"{self.interest_id}","score":0.91,'
                '"relation":"core","importance":"high","reason":"直接涉及制裁清单"}}]}'
            ),
            parsed_json={
                "summary_cn": "摘要",
                "recommended_action_cn": "复核",
                "topic_matches": [
                    {
                        "topic_id": self.interest_id,
                        "score": 0.91,
                        "relation": "core",
                        "importance": "high",
                        "reason": "直接涉及制裁清单",
                    }
                ],
            },
        )


def test_regulatory_interest_analysis_saves_matches(db_session):
    source = _source()
    db_session.add(source)
    interest = RegulatoryInterest(
        name="制裁清单",
        description="关注制裁清单更新",
        include_examples_json=["SDN"],
        exclude_examples_json=[],
        priority="high",
        enabled=True,
        match_threshold=0.7,
    )
    db_session.add(interest)
    db_session.flush()
    document = LegalDocument(
        source_id=source.id,
        collection=REGULATORY_COLLECTION,
        jurisdiction="US",
        authority="OFAC",
        document_key="analysis",
        title="Counter Terrorism Designations",
        document_type="recent_action",
        content_text=("OFAC added entities to the SDN List. ") * 20,
        content_hash="analysis-hash",
        content_status="ready",
    )
    db_session.add(document)
    db_session.commit()

    analysis = analyze_regulatory_document(db_session, document, provider=FakeRegulatoryProvider(interest.id))

    match = db_session.query(RegulatoryInterestMatch).one()
    assert analysis.importance_level == "high"
    assert db_session.query(LLMAnalysis).count() == 1
    assert match.is_match is True
    assert match.score == 0.91
    assert match.importance == "high"


def test_regulatory_interest_payload_uses_title_level_fields(db_session):
    source = _source()
    db_session.add(source)
    db_session.flush()
    interest = RegulatoryInterest(
        name="制裁清单",
        description="关注制裁清单更新",
        include_examples_json=["SDN"],
        exclude_examples_json=[],
        priority="high",
        enabled=True,
        match_threshold=0.7,
    )
    document = LegalDocument(
        source_id=source.id,
        collection=REGULATORY_COLLECTION,
        jurisdiction="US",
        authority="OFAC",
        document_key="title-only",
        title="Counter Terrorism Designations",
        document_type="recent_action",
        abstract="Sanctions List Updates",
        content_text="Very long body that should not be sent to regulatory LLM.",
        content_hash="title-only-hash",
        content_status="ready",
    )

    payload = _interest_payload(document, [interest])

    assert payload["article"]["title"] == "Counter Terrorism Designations"
    assert payload["article"]["abstract"] == "Sanctions List Updates"
    assert "content" not in payload["article"]


def test_regulatory_dynamics_page_renders(db_session):
    source = _source()
    db_session.add(source)
    db_session.flush()
    document = LegalDocument(
        source_id=source.id,
        collection=REGULATORY_COLLECTION,
        jurisdiction="US",
        authority="OFAC",
        document_key="page",
        title="Rendered OFAC Item",
        document_type="recent_action",
        published_date_iso="2026-06-18",
        content_text="content",
        content_hash="page-hash",
        source_tags_json={"category": "Sanctions List Updates"},
        normalized_tags_json=["source:ofac", "date:2026-06-18"],
    )
    db_session.add(document)
    db_session.commit()

    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.get("/regulatory/dynamics")
            detail_response = client.get(f"/regulatory/dynamics/{document.id}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert "Rendered OFAC Item" in response.text
    assert "监管动态" in response.text
    assert detail_response.status_code == 200
    assert "Sanctions List Updates" in detail_response.text
