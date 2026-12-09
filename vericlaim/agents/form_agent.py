"""Form agent: extracts structured fields from the claim form into evidence."""

from __future__ import annotations

from typing import List, Optional

from ..schemas import ClaimInput, Evidence
from ..ingest import AttachmentIssue  # noqa: F401  (re-export convenience)


def _ev(eid: str, claim: str, confidence: float, **attrs) -> Evidence:
    return Evidence(
        evidence_id=eid,
        source_type="form",
        source_ref=f"claim.json#/{eid}",
        claim=claim,
        confidence=confidence,
        attributes=attrs,
    )


def run(claim: ClaimInput) -> List[Evidence]:
    """Produce one evidence per populated claim-form field."""
    evidences: List[Evidence] = []
    inc = claim.incident

    if inc.date:
        evidences.append(_ev(
            "ev-form-incident-date",
            f"La date du sinistre declaree est le {inc.date}.",
            1.0, incident_date=inc.date,
        ))
    if inc.type:
        evidences.append(_ev(
            "ev-form-incident-type",
            f"Le type d'incident declare est '{inc.type}'.",
            1.0, incident_type=inc.type,
        ))
    if inc.description:
        evidences.append(_ev(
            "ev-form-incident-description",
            f"Description declaree : {inc.description}",
            1.0, description=inc.description,
        ))
    if inc.estimated_amount_eur is not None:
        evidences.append(_ev(
            "ev-form-estimated-amount",
            f"Le montant estime declare est de {inc.estimated_amount_eur:g} EUR.",
            1.0, amount_eur=inc.estimated_amount_eur,
        ))
    if inc.location:
        evidences.append(_ev(
            "ev-form-incident-location",
            f"Le lieu declare est : {inc.location}.",
            1.0, location=inc.location,
        ))
    if claim.declared_at:
        evidences.append(_ev(
            "ev-form-declared-at",
            f"Le sinistre a ete declare le {claim.declared_at}.",
            1.0, declared_at=claim.declared_at,
        ))
    if claim.policy.policy_id:
        evidences.append(_ev(
            "ev-form-policy-id",
            f"La police declaree est {claim.policy.policy_id}.",
            1.0, policy_id=claim.policy.policy_id,
        ))
    if claim.policy.deductible_eur is not None:
        evidences.append(_ev(
            "ev-form-deductible",
            f"La franchise declaree est de {claim.policy.deductible_eur:g} EUR.",
            1.0, deductible_eur=claim.policy.deductible_eur,
        ))
    return evidences
