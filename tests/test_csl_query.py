from app.models.csl import CSLManualEnrichment, CSLName, CSLRecord
from app.api.routes_csl import _subject_search_filters
from app.services.csl_importer import import_csl_json
from app.services.csl_query import search_csl_records, search_csl_subjects
from app.services.normalization import normalize_name
from tests.conftest import write_json


def _import_sample(db_session, tmp_path, sample_csl_record) -> CSLRecord:
    file_path = write_json(tmp_path / "csl.json", [sample_csl_record])
    import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)
    return db_session.query(CSLRecord).one()


def test_name_and_alias_search(db_session, tmp_path, sample_csl_record):
    _import_sample(db_session, tmp_path, sample_csl_record)

    by_name = search_csl_records(db_session, q="Acme Co")
    by_alias = search_csl_records(db_session, q="ACME Export")

    assert by_name["total"] == 1
    assert by_alias["total"] == 1


def test_manual_chinese_name_search(db_session, tmp_path, sample_csl_record):
    record = _import_sample(db_session, tmp_path, sample_csl_record)
    enrichment = db_session.query(CSLManualEnrichment).filter_by(record_id=record.id).one()
    enrichment.chinese_name = "艾克米有限公司"
    db_session.add(
        CSLName(
            record_id=record.id,
            name="艾克米有限公司",
            normalized_name=normalize_name("艾克米有限公司"),
            name_type="manual_cn",
            language="zh",
            is_official=False,
        )
    )
    db_session.commit()

    result = search_csl_records(db_session, q="艾克米")
    assert result["total"] == 1


def test_identifier_search(db_session, tmp_path, sample_csl_record):
    _import_sample(db_session, tmp_path, sample_csl_record)

    result = search_csl_records(db_session, identifier="91330000ma1234567x")
    assert result["total"] == 1


def test_subject_search_matches_any_relevant_field(db_session, tmp_path, sample_csl_record):
    record = _import_sample(db_session, tmp_path, sample_csl_record)
    subject = record.subject_link.subject
    subject.manual_enrichment.chinese_name = "艾克米有限公司"
    subject.manual_enrichment.unified_social_credit_code = "91330000MA1234567X"
    db_session.commit()

    assert search_csl_subjects(db_session, q="艾克米")["total"] == 1
    assert search_csl_subjects(db_session, q="91330000ma1234567x")["total"] == 1
    assert search_csl_subjects(db_session, q="1 Main Road")["total"] == 1
    assert search_csl_subjects(db_session, q="89 FR 12345")["total"] == 1


def test_subject_advanced_field_searches_return_subjects(db_session, tmp_path, sample_csl_record):
    _import_sample(db_session, tmp_path, sample_csl_record)

    assert search_csl_subjects(db_session, name="ACME Export")["total"] == 1
    assert search_csl_subjects(db_session, address="Shenzhen")["total"] == 1
    assert search_csl_subjects(db_session, source="BIS Entity")["total"] == 1
    assert search_csl_subjects(db_session, source="EL")["total"] == 1
    assert search_csl_subjects(db_session, program="Entity List")["total"] == 1
    assert search_csl_subjects(db_session, country="CN")["total"] == 1
    assert search_csl_subjects(db_session, csl_id="123")["total"] == 1
    assert search_csl_subjects(db_session, entity_number="E-1")["total"] == 1
    assert search_csl_subjects(db_session, license_policy="denial")["total"] == 1


def test_subject_search_mode_is_mutually_exclusive():
    simple = _subject_search_filters(search_mode="simple", q="Acme", name="Other")
    advanced = _subject_search_filters(search_mode="advanced", q="Acme", name="Other")

    assert simple["query"] == {"q": "Acme"}
    assert advanced["query"] == {"name": "Other"}
