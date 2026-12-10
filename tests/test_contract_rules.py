"""Contract rules found missing by the holdout evaluation (results/holdout-report.md).

Each test builds its own small claim, so the holdout set stays untouched:
  - C-03: an empty incident description goes to human review;
  - C-04: a material contradiction (zone, estimate dated before the incident,
    declared amount far above the estimate) goes to fraud review even when the
    score stays below the high band;
  - a refusal cites the clause that matches its reason (C-02 only for an
    excluded peril, C-01 for a policy without the needed coverage).
"""

import json

import pytest

from vericlaim.consistency import zone_of
from vericlaim.orchestrator import process
from vericlaim.schemas import Decision, Route

POLICIES = [
    {"policy_id": "POL-T-COLL", "product": "t", "effective_from": "2026-01-01", "effective_to": "2026-12-31",
     "coverage": ["collision_damage"], "deductible_eur": 300},
    {"policy_id": "POL-T-TPL", "product": "t", "effective_from": "2026-01-01", "effective_to": "2026-12-31",
     "coverage": ["third_party_liability"], "deductible_eur": 0},
]
SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">
<title>Illustration synthetique d'un dommage sur la {zone}</title><desc>Dommage sur la {zone}.</desc>
<rect width="100" height="100" fill="#eef2f5"/><circle cx="50" cy="50" r="10" fill="#dc4b4b"/></svg>"""


def _claim(tmp_path, *, description="Choc sur la portiere avant gauche.", declared=1500,
           estimate_amount=1500, estimate_date="2026-11-12", estimate_zone="portiere avant gauche",
           image_zone="portiere avant gauche", policy="POL-T-COLL", itype="collision"):
    (tmp_path / "devis.txt").write_text(
        "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\nReference: DEV-T-1\n"
        f"Zone: {estimate_zone}\nMontant total TTC: {estimate_amount} EUR\nDate du devis: {estimate_date}\n",
        encoding="utf-8")
    (tmp_path / "photo.svg").write_text(SVG.format(zone=image_zone), encoding="utf-8")
    claim = {"claim_id": "CLM-T-1", "policy_id": policy, "declared_at": "2026-11-11T10:00:00Z",
             "incident": {"date": "2026-11-10", "type": itype, "description": description},
             "estimated_amount_eur": declared, "attachments": ["photo.svg", "devis.txt"]}
    (tmp_path / "claims.json").write_text(json.dumps([claim]), encoding="utf-8")
    (tmp_path / "policies.json").write_text(json.dumps(POLICIES), encoding="utf-8")
    result = process(str(tmp_path / "claims.json"), claim_id="CLM-T-1",
                     policies_path=str(tmp_path / "policies.json"))
    assert result.decision is not None, result.errors
    return result.decision


def test_baseline_is_covered_automatic(tmp_path):
    d = _claim(tmp_path)
    assert (d.decision, d.route) == (Decision.COVERED, Route.AUTOMATIC)


@pytest.mark.parametrize("text,ends,sides", [
    ("Choc lateral sur la portiere avant gauche", set(), {"left"}),  # a front DOOR is on the side
    ("Leger contact a l'arriere en marche arriere", {"rear"}, set()),
    ("Choc en marche arriere contre un poteau", set(), set()),  # reversing is not a location
    ("Choc frontal, capot enfonce", {"front"}, set()),
    ("pare-chocs avant et capot", {"front"}, set()),
    ("Pare-chocs arriere arrache", {"rear"}, set()),
    ("Va tout droit puis choc", set(), set()),  # "tout droit" = straight ahead
    ("Lateral impact while parking", set(), set()),
    ("Percute par derriere a un stop", {"rear"}, set()),
    ("Rayure cote conducteur", set(), {"left"}),  # driver sits on the left in France
    ("Choc cote passager", set(), {"right"}),
    ("Aile arriere droite rayee", set(), {"right"}),  # a rear WING is a side part
    ("Rear-ended at a red light", {"rear"}, set()),
])
def test_zone_reading(text, ends, sides):
    assert zone_of(text) == (ends, sides)


def test_empty_description_goes_to_human_review(tmp_path):
    d = _claim(tmp_path, description="")
    assert (d.decision, d.route) == (Decision.UNDETERMINED, Route.HUMAN_REVIEW)
    assert "C-03" in d.citations


def test_zone_contradiction_goes_to_fraud_review(tmp_path):
    d = _claim(tmp_path, description="Choc a l'arriere du vehicule en stationnement.",
               estimate_zone="pare-chocs avant et capot", image_zone="pare-chocs avant")
    assert (d.decision, d.route) == (Decision.UNDETERMINED, Route.FRAUD_REVIEW)
    assert "C-04" in d.citations
    assert any(s["name"] == "zone_contradiction" and s["material"] for s in d.fraud_details)


def test_left_vs_right_is_a_contradiction(tmp_path):
    d = _claim(tmp_path, description="Rayure sur la portiere avant droite.")
    assert d.route == Route.FRAUD_REVIEW


def test_estimate_before_incident_goes_to_fraud_review_below_high_band(tmp_path):
    d = _claim(tmp_path, estimate_date="2026-11-01")
    assert d.route == Route.FRAUD_REVIEW
    assert d.fraud_score < 0.60  # routed by the C-04 contradiction rule, not by the score
    assert "C-04" in d.citations


def test_declared_amount_far_above_estimate_goes_to_fraud_review(tmp_path):
    d = _claim(tmp_path, declared=6000, estimate_amount=1500)
    assert d.route == Route.FRAUD_REVIEW


def test_small_amount_gap_is_not_a_contradiction(tmp_path):
    d = _claim(tmp_path, declared=1600, estimate_amount=1500)
    assert (d.decision, d.route) == (Decision.COVERED, Route.AUTOMATIC)


def test_no_coverage_refusal_cites_c01_not_c02(tmp_path):
    d = _claim(tmp_path, policy="POL-T-TPL")
    assert (d.decision, d.route) == (Decision.NOT_COVERED, Route.AUTOMATIC)
    assert "C-01" in d.citations and "C-02" not in d.citations


def test_mechanical_refusal_still_cites_c02(tmp_path):
    d = _claim(tmp_path, itype="mechanical_failure", description="Panne moteur sans choc.")
    assert d.decision == Decision.NOT_COVERED
    assert "C-02" in d.citations
