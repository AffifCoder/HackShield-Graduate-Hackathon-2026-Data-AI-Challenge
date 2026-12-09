"""Blind-arbiter tests: decide() must work with ONLY the EvidenceStore + clauses.

ARCHITECTURE.md requires the arbiter to never see raw claim pieces. These
tests prove it by round-tripping the store through JSON (simulating the
raw files being unavailable) before arbitration.
"""

import json
from pathlib import Path

import pytest

from vericlaim import arbiter
from vericlaim.agents import contract_agent, form_agent, document_agent, image_agent, policy_agent
from vericlaim.evidence_store import store_from_dict, store_to_dict
from vericlaim.ingest import load_claim_bundle
from vericlaim.schemas import Decision, Route

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = ROOT / "data" / "synthetic-dataset" / "claims.json"
POLICIES = ROOT / "data" / "synthetic-dataset" / "policies.json"


def _store_for(claim_id):
    from vericlaim import consistency as consistency_mod, fraud as fraud_mod
    from vericlaim.schemas import EvidenceStore

    loaded = load_claim_bundle(str(CLAIMS), claim_id)
    claim = loaded.claim
    ev = form_agent.run(claim)
    ev += document_agent.run(claim)[0]
    ev += image_agent.run(claim)[0]
    policies = policy_agent.load_policies(str(POLICIES))
    policy = policies.get(claim.policy.policy_id or "")
    ev += policy_agent.run(policy, claim)
    store = EvidenceStore(claim_id=claim_id, evidences=ev)
    store.consistency = consistency_mod.check(claim, ev, policy, loaded.issues)
    store.fraud = fraud_mod.score(claim, ev, store.consistency, loaded.issues)
    return store, claim


@pytest.mark.parametrize("claim_id,exp_decision,exp_route", [
    ("CLM-SYN-001", "covered", "automatic"),
    ("CLM-SYN-002", "undetermined", "human_review"),
    ("CLM-SYN-003", "undetermined", "fraud_review"),
    ("CLM-SYN-004", "not_covered", "automatic"),
])
def test_arbiter_blind_json_roundtrip(claim_id, exp_decision, exp_route):
    store, _claim = _store_for(claim_id)
    # simulate "raw pieces unavailable": serialize store, rebuild from dict
    blind_store = store_from_dict(json.loads(json.dumps(store_to_dict(store))))
    clauses = contract_agent.parse_clauses(contract_agent.default_contract_path())
    decision = arbiter.decide(blind_store, claim_id, clauses)
    assert decision.decision.value == exp_decision
    assert decision.route.value == exp_route
    assert decision.claim_id == claim_id


def test_arbiter_signature_has_no_claim_object():
    import inspect
    params = list(inspect.signature(arbiter.decide).parameters)
    assert params == ["store", "claim_id", "clauses", "use_llm"]
