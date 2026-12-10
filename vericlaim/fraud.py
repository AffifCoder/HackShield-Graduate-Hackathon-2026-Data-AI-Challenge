"""Explainable fraud-risk scorer.

Additive, rule-based scoring: every signal has a weight, a human-readable
explanation and the evidence ids that support it. The score is a risk
indicator for routing - never a fraud accusation (clause C-04).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from .consistency import (audio_date_contradictions, audio_zone_contradictions,
                          zone_contradictions)
from .schemas import ClaimInput, ConsistencyReport, Evidence, FraudReport

# score bands used by the orchestrator/arbiter
BAND_LOW_MAX = 0.30
BAND_REVIEW_MAX = 0.60

_VAGUE_KEYWORDS = ("alleged", "overnight", "unknown", "unclear", "vague",
                   "allegedly", "supposed", "claims")
HIGH_AMOUNT_EUR = 5000.0

# Incident types that can trigger indemnity under a typical auto policy.
# Cross-document amount/date checks only apply to these perils: for excluded
# perils (e.g. mechanical failure) the claim is denied on coverage grounds
# and document mismatches are moot for fraud scoring.
_COLLISION_LIKE = {
    "", "collision", "collision_damage", "accident", "accident_damage",
    "impact", "choc", "collision_with_vehicle", "collision_with_object",
}


def _parse_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    value = value.strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _signal(name: str, weight: float, explanation: str,
            evidence_ids: List[str], material: bool = False) -> Dict[str, Any]:
    """``material``: a material contradiction between the declared date, the
    damage description and the repair estimate. Clause C-04 says such a
    contradiction requires a fraud review on its own, whatever the score."""
    return {
        "name": name,
        "weight": weight,
        "explanation": explanation,
        "evidence_ids": evidence_ids,
        "material": material,
    }


def has_material_contradiction(details: List[Dict[str, Any]]) -> bool:
    return any(s.get("material") for s in details or [])


def score(
    claim: ClaimInput,
    evidences: List[Evidence],
    consistency: ConsistencyReport,
    attachment_issues: Optional[List] = None,
) -> FraudReport:
    signals: List[Dict[str, Any]] = []

    def ev_id(predicate) -> List[str]:
        return [e.evidence_id for e in evidences if predicate(e)]

    inc = claim.incident
    itype = (inc.type or "").lower()
    collision_like = itype in _COLLISION_LIKE

    # 1. Late declaration (>14 days between incident and declaration)
    incident_date = _parse_date(inc.date)
    declared_date = _parse_date(claim.declared_at)
    if incident_date and declared_date:
        delay = (declared_date - incident_date).days
        if delay > 14:
            signals.append(_signal(
                "late_declaration", 0.25,
                f"Delai de declaration de {delay} jours entre l'incident et la declaration.",
                ev_id(lambda e: e.evidence_id in (
                    "ev-form-incident-date", "ev-form-declared-at")),
            ))
    elif incident_date and not declared_date:
        signals.append(_signal(
            "missing_declaration_date", 0.10,
            "Date de declaration absente: le delai de declaration ne peut pas etre verifie.",
            ev_id(lambda e: e.evidence_id == "ev-form-incident-date"),
        ))

    # 2. Amount mismatch between declared estimate and repair document
    #    (only meaningful for covered perils - see _COLLISION_LIKE)
    form_amt = next(
        (e.attributes["amount_eur"] for e in evidences
         if e.source_type.value == "form" and "amount_eur" in e.attributes),
        None,
    )
    doc_evs = [
        e for e in evidences
        if e.source_type.value == "pdf" and "amount_eur" in e.attributes
    ]
    if collision_like and form_amt is not None and doc_evs:
        doc_amt = doc_evs[0].attributes["amount_eur"]
        if doc_amt and doc_amt > 0:
            rel = abs(form_amt - doc_amt) / doc_amt
            if rel > 0.20:
                weight = 0.35 if rel > 0.5 else 0.20
                signals.append(_signal(
                    "amount_mismatch", weight,
                    f"Ecart de {rel:.0%} entre le montant declare ({form_amt:g} EUR) "
                    f"et le devis ({doc_amt:g} EUR).",
                    [e.evidence_id for e in evidences
                     if "amount_eur" in e.attributes],
                    # > 50 %: a material contradiction, not an estimation gap
                    material=rel > 0.5,
                ))

    # 3. Missing or unusable evidence: derived from the attachment-problem
    #    evidences (form_agent / document_agent) so each signal cites them.
    #    ``attachment_issues`` is kept in the signature for compatibility.
    missing = ev_id(lambda e: e.attributes.get("attachment_status") == "missing")
    unusable = ev_id(lambda e: e.attributes.get("attachment_status") in (
        "unreadable", "unsupported", "extraction_failed", "low_quality"))
    if missing:
        signals.append(_signal(
            "missing_documents", 0.20,
            f"{len(missing)} piece(s) declaree(s) absente(s) du dossier.",
            missing,
        ))
    if unusable:
        signals.append(_signal(
            "unusable_documents", 0.15,
            f"{len(unusable)} piece(s) illisible(s), non supportee(s) ou non extraite(s).",
            unusable,
        ))
    unanalyzed = [
        e for e in evidences
        if e.source_type.value == "image" and e.attributes.get("analysis") == "unavailable"
        and not e.attributes.get("attachment_status")  # counted in unusable_documents
    ]
    if unanalyzed:
        signals.append(_signal(
            "images_not_analyzed", 0.10,
            "Une ou plusieurs images n'ont pas pu etre analysees.",
            [e.evidence_id for e in unanalyzed],
        ))

    # 4. Consistency issues escalate the score
    for issue in consistency.issues:
        if issue.startswith("amount_mismatch"):
            continue  # already counted above
        if issue == "incident_date_after_declaration":
            signals.append(_signal(
                "incident_after_declaration", 0.30,
                "La date de l'incident est posterieure a la date de declaration.",
                ev_id(lambda e: e.evidence_id in (
                    "ev-form-incident-date", "ev-form-declared-at")),
            ))
        elif issue == "document_predates_incident" and collision_like:
            signals.append(_signal(
                "document_predates_incident", 0.25,
                "Un document est date d'avant l'incident declare.",
                ev_id(lambda e: "document_date" in e.attributes),
                material=True,
            ))
        elif issue == "zone_contradiction" and collision_like:
            signals.append(_signal(
                "zone_contradiction", 0.35,
                "La zone du dommage declaree contredit celle du devis ou des photos.",
                ev_id(lambda e: e.evidence_id == "ev-form-incident-description")
                + zone_contradictions(inc.description, evidences),
                material=True,
            ))
        elif issue == "audio_zone_contradiction" and collision_like:
            signals.append(_signal(
                "audio_zone_contradiction", 0.30,
                "La zone du dommage citee par l'assure lors de l'appel contredit "
                "la declaration ecrite, le devis ou les photos.",
                audio_zone_contradictions(inc.description, evidences),
                material=True,
            ))
        elif issue == "audio_date_contradiction":
            signals.append(_signal(
                "audio_date_contradiction", 0.30,
                "La date citee par l'assure lors de l'appel differe de la date "
                "de l'incident declaree.",
                ev_id(lambda e: e.evidence_id == "ev-form-incident-date")
                + audio_date_contradictions(inc.date, evidences),
                material=True,
            ))
        elif issue.startswith("incident_before_policy") or issue.startswith("incident_after_policy"):
            signals.append(_signal(
                "incident_outside_policy_window", 0.30,
                "L'incident est hors de la periode de validite de la police.",
                ev_id(lambda e: e.evidence_id == "ev-form-incident-date"),
            ))
        elif issue == "damage_observed_but_mechanical_failure_declared":
            signals.append(_signal(
                "type_damage_contradiction", 0.20,
                "Des dommages visuels sont observes alors qu'une panne mecanique est declaree.",
                ev_id(lambda e: e.source_type.value == "image"),
            ))

    # 5a. Instructions hidden in a claim document (prompt injection attempt).
    #     Weight 0.30 = review band: a human looks at the claim. Not a fraud
    #     accusation by itself.
    injected = ev_id(lambda e: e.attributes.get("embedded_instructions"))
    if injected:
        signals.append(_signal(
            "embedded_instructions", 0.30,
            "Un document contient un texte adresse au systeme de traitement "
            "(tentative de manipulation possible) : ignore, revue humaine.",
            injected,
        ))

    # 5. Vague / suspicious wording in the declaration
    desc = (inc.description or "").lower()
    if any(k in desc for k in _VAGUE_KEYWORDS):
        signals.append(_signal(
            "vague_description", 0.10,
            "La description de l'incident est vague ou attribuee a un tiers non identifie.",
            ev_id(lambda e: e.evidence_id == "ev-form-incident-description"),
        ))

    # 6. Unusually high claimed amount
    if form_amt is not None and form_amt > HIGH_AMOUNT_EUR:
        signals.append(_signal(
            "high_claimed_amount", 0.15,
            f"Le montant declare ({form_amt:g} EUR) est eleve pour un sinistre automobile.",
            ev_id(lambda e: "amount_eur" in e.attributes),
        ))

    total = min(1.0, sum(s["weight"] for s in signals))
    explanations = [s["explanation"] for s in signals] or [
        "Aucun signal de fraude detecte dans les elements disponibles."
    ]
    return FraudReport(
        score=round(total, 4),
        signals=explanations,
        details=signals,
    )


def band(score_value: float) -> str:
    if score_value < BAND_LOW_MAX:
        return "low"
    if score_value < BAND_REVIEW_MAX:
        return "review"
    return "high"
