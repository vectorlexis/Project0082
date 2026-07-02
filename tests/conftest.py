import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base, import_models


@pytest.fixture()
def db_session(tmp_path):
    import_models()
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}", future=True)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    with Session() as session:
        yield session
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def sample_csl_record():
    return {
        "id": "123",
        "entity_number": "E-1",
        "source": "BIS Entity List",
        "source_list_url": "https://example.test/list",
        "source_information_url": "https://example.test/info",
        "type": "Entity",
        "name": "Acme Co., Ltd.",
        "alt_names": ["Acme Limited", {"name": "ACME Export"}],
        "addresses": [
            {
                "address1": "1 Main Road",
                "city": "Shenzhen",
                "country": "China",
                "postal_code": "518000",
            }
        ],
        "ids": [
            {"type": "Unified Social Credit Code", "id": "  91330000MA1234567X "},
            {"type": "SWIFT/BIC", "number": "abcdcnsh"},
        ],
        "programs": ["Entity List"],
        "license_requirement": "For all items subject to the EAR",
        "license_policy": "Presumption of denial",
        "federal_register_notice": "89 FR 12345",
    }


def write_json(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path

