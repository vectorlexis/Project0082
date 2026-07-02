from fastapi.testclient import TestClient

from app.db.session import get_db
from app.main import app
from app.models.legal import LegalDocument, LegalSource
from app.models.llm import LLMAnalysis
from app.services.regulatory_analysis import REGULATORY_INTEREST_PROMPT_VERSION
from app.services.regulatory_monitor import RegulatoryRunResult


def test_home_only_shows_high_and_critical(db_session):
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
    high_doc = LegalDocument(
        source_id=source.id,
        jurisdiction="US",
        authority="Federal Register",
        document_key="high",
        title="High Impact Notice",
        document_type="notice",
        content_text="content",
        content_hash="hash1",
    )
    low_doc = LegalDocument(
        source_id=source.id,
        jurisdiction="US",
        authority="Federal Register",
        document_key="low",
        title="Low Impact Notice",
        document_type="notice",
        content_text="content",
        content_hash="hash2",
    )
    db_session.add_all([high_doc, low_doc])
    db_session.flush()
    db_session.add_all(
        [
            LLMAnalysis(
                target_type="legal_document",
                target_id=high_doc.id,
                provider="fake",
                model="fake",
                prompt_version=REGULATORY_INTEREST_PROMPT_VERSION,
                input_hash="h",
                raw_output="{}",
                parsed_json={},
                summary_cn="high summary",
                importance_level="high",
                importance_score=0.8,
            ),
            LLMAnalysis(
                target_type="legal_document",
                target_id=low_doc.id,
                provider="fake",
                model="fake",
                prompt_version=REGULATORY_INTEREST_PROMPT_VERSION,
                input_hash="l",
                raw_output="{}",
                parsed_json={},
                summary_cn="low summary",
                importance_level="low",
                importance_score=0.1,
            ),
        ]
    )
    db_session.commit()

    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.get("/")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert "High Impact Notice" in response.text
    assert "Low Impact Notice" not in response.text


def test_manual_monitor_form_redirects_home_with_notice(db_session, monkeypatch):
    def fake_seed(db):
        return None

    def fake_run(db, source_name=None):
        return [
            RegulatoryRunResult(
                source_id="source-1",
                status="success",
                items_seen=3,
                items_added=2,
                items_updated=1,
            )
        ]

    def override_db():
        yield db_session

    monkeypatch.setattr("app.api.routes_regulatory.seed_default_regulatory_sources", fake_seed)
    monkeypatch.setattr("app.api.routes_regulatory.run_enabled_regulatory_sources", fake_run)
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.post(
                "/regulatory/run/bis",
                headers={"accept": "text/html"},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 303
    assert response.headers["location"].startswith("/?notice=")
