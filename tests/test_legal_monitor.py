from datetime import date

from app.models.change_event import ChangeEvent
from app.models.legal import LegalDocument, LegalDocumentVersion, LegalSource
from app.services.legal_monitor import (
    ParsedLegalItem,
    generate_document_key,
    run_enabled_sources,
    upsert_legal_document,
)
from app.parsers.eu_trade import EUTradeParser


def _source(parser_name: str = "fake") -> LegalSource:
    return LegalSource(
        jurisdiction="US",
        authority="Federal Register",
        name=f"Source {parser_name}",
        source_type="api",
        base_url="https://example.test",
        enabled=True,
        fetch_interval_minutes=1440,
        parser_name=parser_name,
        keywords_json=[],
    )


def _item(key: str = "doc-key", content: str = "content") -> ParsedLegalItem:
    body = (content + " ") * 80
    return ParsedLegalItem(
        document_key=key,
        title="Export control notice",
        document_type="notice",
        official_url="https://example.test/doc",
        published_date="2026-06-16",
        abstract="abstract",
        raw_metadata={"id": key},
        raw_content=body,
        markdown=f"# Notice\n\n{body}",
        content_text=body,
    )


def test_document_key_is_stable():
    key1 = generate_document_key("US", "Federal Register", "2026-1", "https://x", "Title", "2026-06-16")
    key2 = generate_document_key("US", "Federal Register", "2026-1", "https://x", "Title", "2026-06-16")
    assert key1 == key2


def test_new_legal_document_generates_change_event(db_session, tmp_path):
    source = _source()
    db_session.add(source)
    db_session.commit()

    status = upsert_legal_document(db_session, source, _item(), data_dir=tmp_path, run_llm=False)

    assert status == "added"
    assert db_session.query(LegalDocument).count() == 1
    assert db_session.query(ChangeEvent).filter_by(event_type="legal_doc_added").count() == 1


def test_content_hash_change_generates_version(db_session, tmp_path):
    source = _source()
    db_session.add(source)
    db_session.commit()
    upsert_legal_document(db_session, source, _item(content="old"), data_dir=tmp_path, run_llm=False)

    status = upsert_legal_document(db_session, source, _item(content="new"), data_dir=tmp_path, run_llm=False)

    document = db_session.query(LegalDocument).one()
    assert status == "updated"
    assert db_session.query(LegalDocumentVersion).filter_by(document_id=document.id).count() == 2
    assert db_session.query(ChangeEvent).filter_by(event_type="legal_doc_updated").count() == 1


def test_metadata_only_document_does_not_write_empty_markdown(db_session, tmp_path):
    source = _source()
    db_session.add(source)
    db_session.commit()
    item = ParsedLegalItem(
        document_key="pending",
        title="EUR-Lex pending",
        document_type="official_journal",
        official_url="https://eur-lex.europa.eu/example",
        raw_metadata={"id": "pending"},
        raw_content="",
        markdown="",
        content_text="",
        content_status="metadata_only",
        content_error="HTTP 202 empty body",
    )

    upsert_legal_document(db_session, source, item, data_dir=tmp_path, run_llm=False)

    document = db_session.query(LegalDocument).one()
    assert document.content_status == "metadata_only"
    assert document.markdown_path is None
    assert document.content_error == "HTTP 202 empty body"


def test_source_failure_does_not_block_other_sources(db_session, tmp_path, monkeypatch):
    bad = _source("bad")
    good = _source("good")
    db_session.add_all([bad, good])
    db_session.commit()

    class BadParser:
        def fetch(self, start_date: date | None = None, end_date: date | None = None):
            raise RuntimeError("boom")

    class GoodParser:
        def fetch(self, start_date: date | None = None, end_date: date | None = None):
            return [_item(key="good-doc")]

    def fake_build_parser(source):
        return BadParser() if source.parser_name == "bad" else GoodParser()

    monkeypatch.setattr("app.services.legal_monitor.build_parser", fake_build_parser)
    results = run_enabled_sources(db_session, data_dir=tmp_path, run_llm=False)

    assert {result.status for result in results} == {"failed", "success"}
    assert db_session.query(LegalDocument).count() == 1


def test_eu_trade_filters_language_navigation_links():
    source = _source("eu_trade")
    source.base_url = "https://policy.trade.ec.europa.eu/help-exporters-and-importers/exporting-dual-use-items_en"
    parser = EUTradeParser(source)
    html = """
    <a href="/help-exporters-and-importers/exporting-dual-use-items_fi">fi suomi</a>
    <a href="/help-exporters-and-importers/exporting-dual-use-items_en">Exporting dual-use items</a>
    <a href="/news/dual-use-export-control-update_en">Dual-use export control update</a>
    """

    links = parser._extract_links(html, source.base_url)

    titles = [title for title, _ in links]
    assert "fi suomi" not in titles
    assert "Exporting dual-use items" in titles
    assert "Dual-use export control update" in titles
