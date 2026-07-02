from app.llm.base import LLMAnalysisResult, LLMInput, result_from_raw
from app.models.legal import LegalDocument, LegalSource
from app.models.llm import LLMAnalysis
from app.services.llm_analysis_service import analyze_legal_document


class FakeProvider:
    provider = "fake"
    model = "fake-model"

    def __init__(self, raw: str):
        self.raw = raw

    def analyze_importance(self, item: LLMInput) -> LLMAnalysisResult:
        return result_from_raw(self.provider, self.model, self.raw)


def _document(db_session) -> LegalDocument:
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
        title="Title",
        document_type="notice",
        official_url="https://example.test/doc",
        content_text="content",
        content_hash="hash",
    )
    db_session.add(document)
    db_session.commit()
    return document


def test_llm_json_parse_success_and_saved(db_session):
    document = _document(db_session)
    provider = FakeProvider(
        '{"importance_level":"high","importance_score":0.8,"summary_cn":"摘要","reason_cn":"理由","recommended_action_cn":"复核"}'
    )

    analysis = analyze_legal_document(db_session, document, provider=provider)

    assert analysis.importance_level == "high"
    assert analysis.summary_cn == "摘要"
    assert analysis.status == "success"
    assert analysis.is_usable is True
    assert analysis.target_content_hash == document.content_hash
    assert db_session.query(LLMAnalysis).count() == 1


def test_llm_json_parse_failure_saves_raw_output(db_session):
    document = _document(db_session)
    provider = FakeProvider("not json")

    analysis = analyze_legal_document(db_session, document, provider=provider)

    assert analysis.importance_level == "unknown"
    assert analysis.raw_output == "not json"
    assert analysis.parsed_json is None
    assert analysis.status == "invalid_json"
    assert analysis.is_usable is False
