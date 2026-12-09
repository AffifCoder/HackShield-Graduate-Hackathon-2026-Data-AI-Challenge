"""End-to-end pipeline tests on the synthetic dataset (heuristic mode, no API key)."""

import json
from pathlib import Path

import pytest

from vericlaim.orchestrator import process
from vericlaim.evidence_store import validate_citations
from vericlaim.agents import contract_agent

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = ROOT / "data" / "synthetic-dataset" / "claims.json"
EXPECTED = {
    e["claim_id"]: e
    for e in json.loads(
        (ROOT / "data" / "synthetic-dataset" / "expected-results.json").read_text()
    )
}


@pytest.mark.parametrize("claim_id", ["CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"])
def test_synthetic_case_matches_expected(claim_id):
    result = process(str(CLAIMS), claim_id=claim_id)
    assert result.decision is not None, result.errors
    exp = EXPECTED[claim_id]
    assert result.decision.decision.value == exp["coverage_decision"]
    assert result.decision.route.value == exp["route"]
    for cid in exp["required_citations"]:
        assert cid in result.decision.citations


def test_demo_claim_unknown_policy_goes_to_human_review():
    # The demo's POL-SYN-001 is not in policies.json: coverage cannot be
    # verified against a policy record, so the safety guard must refuse an
    # automatic decision (audit A3).
    result = process(str(ROOT / "data" / "sample-claim"))
    d = result.decision
    assert d.decision.value == "undetermined"
    assert d.route.value == "human_review"
    # the demo also declares no incident type: both failed conditions named
    assert d.review_reasons == ["policy_not_found", "incident_type_missing"]
    assert "C-01" not in d.citations and "C-05" not in d.citations
    assert d.citations == ["C-03", "ev-form-policy-id"]


def test_invalid_store_never_reaches_the_arbiter(monkeypatch):
    """ARCHITECTURE.md: the arbiter receives only validated store content."""
    from vericlaim import arbiter, orchestrator
    from vericlaim.agents import form_agent
    from vericlaim.schemas import Evidence

    original = form_agent.run

    def with_blank_claim(claim, issues=None):
        return original(claim, issues) + [Evidence(
            evidence_id="ev-form-blank", source_type="form",
            claim="   ", confidence=1.0)]

    def must_not_run(*a, **k):
        raise AssertionError("arbiter called on an invalid store")

    monkeypatch.setattr(form_agent, "run", with_blank_claim)
    monkeypatch.setattr(arbiter, "decide", must_not_run)
    result = orchestrator.process(str(CLAIMS), claim_id="CLM-SYN-001")
    d = result.decision
    assert d.decision.value == "undetermined"
    assert d.route.value == "human_review"
    assert d.error_state.value == "extraction_failed"
    assert d.review_reasons == ["store_validation:ev-form-blank: empty claim text"]


def test_covered_case_applies_deductible():
    # Deductible arithmetic (C-05) on a claim whose policy IS on record.
    d = process(str(CLAIMS), claim_id="CLM-SYN-001").decision
    assert d.decision.value == "covered"
    assert d.route.value == "automatic"
    assert d.eligible_amount_eur == pytest.approx(1550.0)  # 1850 - 300
    assert "C-01" in d.citations and "C-05" in d.citations


def test_evidence_store_schema_shape():
    result = process(str(CLAIMS), claim_id="CLM-SYN-001")
    store = result.evidence_store
    assert store is not None
    assert store.claim_id == "CLM-SYN-001"
    assert all(e.evidence_id.startswith("ev-") for e in store.evidences)
    assert 0.0 <= store.fraud.score <= 1.0
    assert store.consistency.status.value in ("consistent", "ambiguous", "inconsistent")


def test_all_citations_valid():
    clauses = contract_agent.parse_clauses(contract_agent.default_contract_path())
    for cid in EXPECTED:
        result = process(str(CLAIMS), claim_id=cid)
        assert validate_citations(result.decision, result.evidence_store, clauses) == []


@pytest.mark.parametrize("claim_id", ["CLM-SYN-001", "CLM-SYN-002",
                                      "CLM-SYN-003", "CLM-SYN-004", None])
def test_fraud_signals_cite_existing_evidence(claim_id):
    # claim_id None = the demo claim in data/sample-claim
    src = str(CLAIMS) if claim_id else str(ROOT / "data" / "sample-claim")
    result = process(src, claim_id=claim_id)
    store = result.evidence_store
    for detail in result.decision.fraud_details:
        # every signal must cite at least one evidence, and each must exist
        assert detail.get("evidence_ids"), f"{detail['name']} cites no evidence"
        for eid in detail["evidence_ids"]:
            assert store.get(eid) is not None


def test_missing_claim_is_invalid_input():
    result = process(str(ROOT / "nonexistent-path"))
    assert result.error_state is not None
    assert result.error_state.value == "invalid_input"
