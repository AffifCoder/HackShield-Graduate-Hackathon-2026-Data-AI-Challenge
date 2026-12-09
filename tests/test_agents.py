from pathlib import Path

from vericlaim.agents import contract_agent, document_agent, form_agent, image_agent
from vericlaim.ingest import load_claim_bundle

ROOT = Path(__file__).resolve().parents[1]


def _claim():
    return load_claim_bundle(str(ROOT / "data" / "sample-claim")).claim


def test_form_agent_extracts_fields():
    evs = form_agent.run(_claim())
    ids = {e.evidence_id for e in evs}
    assert "ev-form-incident-date" in ids
    assert "ev-form-estimated-amount" in ids
    assert all(e.source_type.value == "form" for e in evs)
    date_ev = next(e for e in evs if e.evidence_id == "ev-form-incident-date")
    assert date_ev.attributes["incident_date"] == "2026-11-17"


def test_document_agent_extracts_estimate():
    evs, errors = document_agent.run(_claim())
    assert not errors
    by_id = {e.evidence_id: e for e in evs}
    amount = by_id["ev-pdf-repair-estimate-amount"]
    assert amount.attributes["amount_eur"] == 1850
    assert by_id["ev-pdf-repair-estimate-date"].attributes["document_date"] == "2026-11-18"


def test_image_agent_svg_damage_and_clear():
    evs, errors = image_agent.run(_claim())
    assert not errors
    by_id = {e.evidence_id: e for e in evs}
    damage = by_id["ev-image-damage-left-side-portiere"]
    assert damage.attributes["severity"] == "moderate"
    clear = by_id["ev-image-damage-front-bumper-pare-chocs"]
    assert clear.attributes["severity"] == "none"


def test_contract_agent_parses_all_clauses():
    clauses = contract_agent.parse_clauses(contract_agent.default_contract_path())
    ids = {c.clause_id for c in clauses}
    assert {"C-01", "C-02", "C-03", "C-04", "C-05"} <= ids


def test_contract_agent_retrieval_relevant_first():
    claim = load_claim_bundle(
        str(ROOT / "data" / "synthetic-dataset" / "claims.json"), "CLM-SYN-004"
    ).claim
    clauses, _ = contract_agent.run(contract_agent.default_contract_path(), claim)
    assert clauses[0].clause_id == "C-02"
