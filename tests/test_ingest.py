import json
from pathlib import Path

import pytest

from vericlaim.ingest import IngestError, load_claim, load_claim_bundle
from vericlaim.schemas import ErrorState

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = ROOT / "data" / "synthetic-dataset" / "claims.json"


def test_load_sample_claim_folder():
    loaded = load_claim_bundle(str(ROOT / "data" / "sample-claim"))
    assert loaded.claim.claim_id == "CLM-DEMO-001"
    assert len(loaded.claim.attachments) == 4
    assert all(i.status == "ok" for i in loaded.issues)


def test_load_synthetic_claim_by_id():
    loaded = load_claim_bundle(str(CLAIMS), "CLM-SYN-001")
    assert loaded.claim.incident.type == "collision"
    assert loaded.claim.incident.estimated_amount_eur == 1850
    assert loaded.claim.policy.policy_id == "POL-SYN-AUTO-001"


def test_missing_claim_id_in_list_is_invalid_input():
    with pytest.raises(IngestError) as ei:
        load_claim(str(CLAIMS))
    assert ei.value.error_state == ErrorState.INVALID_INPUT


def test_unknown_claim_id_is_invalid_input():
    with pytest.raises(IngestError) as ei:
        load_claim_bundle(str(CLAIMS), "CLM-NOPE")
    assert ei.value.error_state == ErrorState.INVALID_INPUT


def test_missing_path_is_invalid_input():
    with pytest.raises(IngestError) as ei:
        load_claim_bundle(str(ROOT / "does-not-exist"))
    assert ei.value.error_state == ErrorState.INVALID_INPUT


def test_missing_attachment_reported_not_crashing(tmp_path):
    claim = {
        "claim_id": "CLM-T-1",
        "incident": {"date": "2026-01-01", "description": "test"},
        "attachments": [{"type": "image", "path": "nope.png"}],
    }
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    loaded = load_claim_bundle(str(tmp_path))
    assert loaded.issues[0].status == "missing"


def test_unsupported_attachment_type(tmp_path):
    claim = {
        "claim_id": "CLM-T-2",
        "incident": {"date": "2026-01-01"},
        "attachments": [{"type": "image", "path": "file.xyz"}],
    }
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    loaded = load_claim_bundle(str(tmp_path))
    assert loaded.issues[0].status == "unsupported_type"
