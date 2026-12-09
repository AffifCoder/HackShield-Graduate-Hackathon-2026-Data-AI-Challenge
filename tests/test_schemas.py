import json
from pathlib import Path

import jsonschema
import pytest

from vericlaim.schemas import EvidenceStore

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "contracts" / "evidence-store.schema.json").read_text())
EXPECTED = json.loads(
    (ROOT / "data" / "sample-claim" / "expected-evidence-store.json").read_text()
)


def test_expected_store_matches_contract_schema():
    jsonschema.validate(EXPECTED, SCHEMA)


def test_expected_store_parses_as_pydantic():
    store = EvidenceStore.model_validate(EXPECTED)
    assert store.claim_id == "CLM-DEMO-001"
    assert len(store.evidences) == 6
    assert store.fraud.score == pytest.approx(0.12)


def test_evidence_id_pattern_enforced():
    bad = dict(EXPECTED)
    bad["evidences"] = [dict(EXPECTED["evidences"][0], evidence_id="BAD ID")]
    with pytest.raises(Exception):
        EvidenceStore.model_validate(bad)


def test_confidence_bounds_enforced():
    bad = dict(EXPECTED)
    bad["evidences"] = [dict(EXPECTED["evidences"][0], confidence=1.5)]
    with pytest.raises(Exception):
        EvidenceStore.model_validate(bad)
