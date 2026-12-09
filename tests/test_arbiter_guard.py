"""Pipeline-level tests for the arbiter safety guard (audit A3).

Every case runs through orchestrator.process, not just arbiter.decide(), and
must end in human_review: no automatic decision without a known policy, a
parsed contract, a known peril and citations of both a clause and evidence.
"""

import json
import shutil
from pathlib import Path

import pytest

from vericlaim import arbiter, orchestrator
from vericlaim.schemas import ErrorState, Route

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = ROOT / "data" / "synthetic-dataset" / "claims.json"
SAMPLE = ROOT / "data" / "sample-claim"


def _sample_variant(tmp_path: Path, **incident_or_policy) -> Path:
    """Copy the sample claim and patch incident/policy fields."""
    dst = tmp_path / "claim"
    shutil.copytree(SAMPLE, dst)
    cj = json.loads((dst / "claim.json").read_text(encoding="utf-8"))
    for key, value in incident_or_policy.items():
        section, field = key.split("__")
        cj[section][field] = value
    (dst / "claim.json").write_text(json.dumps(cj), encoding="utf-8")
    return dst


def _with_arbiter_citations(monkeypatch, mutate):
    original = arbiter.decide

    def patched(*args, **kwargs):
        d = original(*args, **kwargs)
        d.citations = mutate(list(d.citations))
        return d

    monkeypatch.setattr(arbiter, "decide", patched)


def test_a_fabricated_evidence_id_rejected(monkeypatch):
    _with_arbiter_citations(monkeypatch, lambda c: c + ["ev-fabricated-xyz"])
    d = orchestrator.process(str(CLAIMS), claim_id="CLM-SYN-001").decision
    assert d.error_state == ErrorState.CITATION_INVALID
    assert d.route == Route.HUMAN_REVIEW
    assert "ev-fabricated-xyz" not in d.citations


def test_b_empty_citation_list_rejected(monkeypatch):
    _with_arbiter_citations(monkeypatch, lambda c: [])
    d = orchestrator.process(str(CLAIMS), claim_id="CLM-SYN-001").decision
    assert d.error_state == ErrorState.CITATION_INVALID
    assert d.route == Route.HUMAN_REVIEW


def test_c_unknown_policy_goes_to_human_review(tmp_path):
    src = _sample_variant(
        tmp_path, policy__policy_id="POL-NOT-IN-DB", incident__type="collision")
    d = orchestrator.process(str(src)).decision
    assert d.route == Route.HUMAN_REVIEW
    assert d.review_reasons == [arbiter.POLICY_NOT_FOUND]
    # only C-03 + the policy-id evidence: nothing from the blocked approval
    assert d.citations == ["C-03", "ev-form-policy-id"]
    assert d.error_state == ErrorState.NEEDS_HUMAN_REVIEW
    assert "POL-NOT-IN-DB" in d.explanation


@pytest.mark.parametrize("peril", ["theft", "fire"])
def test_d_e_unknown_peril_under_collision_cover(tmp_path, peril):
    # policy__coverage is the sample's "dommages collision"; the policy id is
    # pointed at a real policy record so only the peril is in question.
    src = _sample_variant(
        tmp_path, incident__type=peril, policy__policy_id="POL-SYN-AUTO-001",
        policy__coverage="dommages collision")
    d = orchestrator.process(str(src)).decision
    assert d.route == Route.HUMAN_REVIEW
    assert d.decision.value == "undetermined"
    assert d.review_reasons == [arbiter.PERIL_UNKNOWN]
    assert d.citations == ["C-03", "ev-form-incident-type"]
    assert peril in d.explanation


@pytest.mark.parametrize("contract", ["missing", "empty"])
@pytest.mark.parametrize("claim_id", ["CLM-SYN-001", "CLM-SYN-002",
                                      "CLM-SYN-003", "CLM-SYN-004"])
def test_f_no_contract_means_no_automatic_decision(tmp_path, contract, claim_id):
    path = tmp_path / "contract.md"
    if contract == "empty":
        path.write_text("", encoding="utf-8")
    d = orchestrator.process(str(CLAIMS), claim_id=claim_id,
                             contract_path=str(path)).decision
    assert d.route != Route.AUTOMATIC
    assert d.needs_human_review
    if claim_id in ("CLM-SYN-001", "CLM-SYN-004"):  # automatic when contract present
        assert arbiter.CONTRACT_UNAVAILABLE in d.review_reasons
        assert not {"C-01", "C-02", "C-05"} & set(d.citations)
