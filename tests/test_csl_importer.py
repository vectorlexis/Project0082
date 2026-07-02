from app.models.change_event import ChangeEvent
from app.models.csl import CSLIdentifier, CSLRecord, CSLSubject, CSLSubjectRecord
from app.services.csl_importer import generate_source_record_key, import_csl_json
from tests.conftest import write_json


def test_source_record_key_does_not_conflict_when_source_differs(sample_csl_record):
    other = dict(sample_csl_record)
    other["source"] = "OFAC Non-SDN"
    assert generate_source_record_key(sample_csl_record) != generate_source_record_key(other)


def test_ids_import_to_identifiers_not_primary_key(db_session, tmp_path, sample_csl_record):
    file_path = write_json(tmp_path / "csl.json", [sample_csl_record])
    result = import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)

    assert result.inserted_records == 1
    record = db_session.query(CSLRecord).one()
    identifiers = db_session.query(CSLIdentifier).filter_by(record_id=record.id).all()
    assert record.id != "123"
    assert {item.id_type for item in identifiers} == {"Unified Social Credit Code", "SWIFT/BIC"}
    assert {item.id_value for item in identifiers} == {"91330000MA1234567X", "ABCDCNSH"}


def test_country_values_import_to_standard_codes(db_session, tmp_path, sample_csl_record):
    record_payload = dict(sample_csl_record)
    record_payload["addresses"] = [{"address1": "1 Main Road", "country": "United Kingdom"}]
    file_path = write_json(tmp_path / "csl.json", [record_payload])

    import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)

    record = db_session.query(CSLRecord).one()
    assert record.country_primary == "GB"
    assert record.addresses[0].country == "GB"


def test_official_csl_results_wrapper_imports_records(db_session, tmp_path, sample_csl_record):
    file_path = write_json(
        tmp_path / "consolidated.json",
        {"results": [sample_csl_record], "total": 1},
    )
    result = import_csl_json(file_path, "consolidated.json", db=db_session, data_dir=tmp_path)

    assert result.status == "success"
    assert result.inserted_records == 1
    assert db_session.query(CSLRecord).count() == 1


def test_reimport_same_file_does_not_duplicate(db_session, tmp_path, sample_csl_record):
    file_path = write_json(tmp_path / "csl.json", [sample_csl_record])
    first = import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)
    second = import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)

    assert first.inserted_records == 1
    assert second.inserted_records == 0
    assert second.unchanged_records == 1
    assert db_session.query(CSLRecord).count() == 1


def test_payload_change_updates_record_and_generates_event(db_session, tmp_path, sample_csl_record):
    first_file = write_json(tmp_path / "first.json", [sample_csl_record])
    import_csl_json(first_file, "first.json", db=db_session, data_dir=tmp_path)

    changed = dict(sample_csl_record)
    changed["remarks"] = "Updated remarks"
    second_file = write_json(tmp_path / "second.json", [changed])
    result = import_csl_json(second_file, "second.json", db=db_session, data_dir=tmp_path)

    assert result.updated_records == 1
    assert db_session.query(CSLRecord).count() == 1
    assert (
        db_session.query(ChangeEvent)
        .filter(ChangeEvent.event_type == "csl_record_updated")
        .count()
        == 1
    )


def test_duplicate_official_id_across_sources_aggregates_to_one_subject(
    db_session, tmp_path, sample_csl_record
):
    other = dict(sample_csl_record)
    other["source"] = "Sectoral Sanctions Identifications List (SSI) - Treasury Department"
    file_path = write_json(tmp_path / "csl.json", [sample_csl_record, other])

    result = import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)

    assert result.inserted_records == 2
    assert db_session.query(CSLRecord).count() == 2
    assert db_session.query(CSLSubject).count() == 1
    subject = db_session.query(CSLSubject).one()
    assert db_session.query(CSLSubjectRecord).filter_by(subject_id=subject.id).count() == 2


def test_same_weak_name_without_strong_evidence_does_not_merge(db_session, tmp_path):
    first = {
        "id": "A-1",
        "entity_number": "A-1",
        "source": "List A",
        "type": "Entity",
        "name": "Example Trading Ltd.",
        "source_list_url": "https://example.test/a",
    }
    second = {
        "id": "B-1",
        "entity_number": "B-1",
        "source": "List B",
        "type": "Entity",
        "name": "Example Trading Ltd.",
        "source_list_url": "https://example.test/b",
    }
    file_path = write_json(tmp_path / "csl.json", [first, second])

    import_csl_json(file_path, "csl.json", db=db_session, data_dir=tmp_path)

    assert db_session.query(CSLRecord).count() == 2
    assert db_session.query(CSLSubject).count() == 2
