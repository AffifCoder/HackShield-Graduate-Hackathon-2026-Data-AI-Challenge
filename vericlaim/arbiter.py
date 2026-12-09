"""Blind arbiter: produces the coverage decision.

Receives ONLY the EvidenceStore and the parsed contract clauses - never raw
claim files or attachments. All facts it reasons over are citable evidence.
Decision rules are deterministic; Gemini may polish the explanation text.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import fraud as fraud_mod
from .schemas import (
    ClaimInput, Clause, Decision, DecisionOutput, ErrorState,
    EvidenceStore, Route,
)

# incident.type -> coverage key expected in the policy coverages list
_INCIDENT_TO_COVERAGE = {
    "collision": "collision_damage",
    "collision_damage": "collision_damage",
    "accident": "collision_damage",
    "accident_damage": "collision_damage",
    "impact": "collision_damage",
    "choc": "collision_damage",
}
_EXCLUDED_TYPES = {"mechanical_failure", "breakdown", "panne", "wear", "usure"}


def _ev_attr(store: EvidenceStore, evidence_id: str, key: str) -> Any:
    e = store.get(evidence_id)
    return e.attributes.get(key) if e else None


def _first_amount(store: EvidenceStore, source: str) -> Optional[float]:
    for e in store.evidences:
        if e.source_type.value == source and "amount_eur" in e.attributes:
            return e.attributes["amount_eur"]
    return None


def _has_doc_evidence(store: EvidenceStore) -> bool:
    return any(e.source_type.value == "pdf" for e in store.evidences)


def _has_analyzed_image(store: EvidenceStore) -> bool:
    return any(
        e.source_type.value == "image" and e.attributes.get("analysis") != "unavailable"
        for e in store.evidences
    )


def _coverages(store: EvidenceStore, claim: ClaimInput) -> List[str]:
    ev = store.get("ev-contract-coverages")
    if ev and isinstance(ev.attributes.get("coverages"), list):
        return [str(c) for c in ev.attributes["coverages"]]
    # Fallback: free-text coverage declared on the claim form
    cov = claim.policy.coverage or ""
    return [cov] if cov else []


def _incident_covered(store: EvidenceStore, claim: ClaimInput) -> Optional[bool]:
    """Return True/False when coverage can be decided, None when unknown."""
    itype = (claim.incident.type or "").lower()
    coverages = _coverages(store, claim)
    if not coverages:
        return None
    cov_text = " ".join(coverages).lower()

    if itype in _EXCLUDED_TYPES or "mechanical" in itype or "failure" in itype:
        return False
    required = _INCIDENT_TO_COVERAGE.get(itype)
    if required is None:
        # Unknown incident type: covered only if some damage coverage exists
        return any(k in cov_text for k in ("collision", "damage", "dommage"))
    return required in cov_text or any(k in cov_text for k in ("collision", "damage", "dommage", "tous"))


def _clause_text(clauses: List[Clause], clause_id: str) -> str:
    for c in clauses:
        if c.clause_id == clause_id:
            return c.text
    return ""


def _deductible(store: EvidenceStore, claim: ClaimInput) -> float:
    d = _ev_attr(store, "ev-contract-deductible", "deductible_eur")
    if d is None:
        d = claim.policy.deductible_eur
    try:
        return float(d or 0.0)
    except (TypeError, ValueError):
        return 0.0


def decide(
    store: EvidenceStore,
    claim: ClaimInput,
    clauses: List[Clause],
    use_llm: bool = False,
) -> DecisionOutput:
    """Arbitrate a claim using only store + clauses. Returns DecisionOutput."""
    fraud = store.fraud
    consistency = store.consistency
    score = fraud.score if fraud else 0.0
    band = fraud_mod.band(score)
    citations: List[str] = []
    review_reasons: List[str] = []
    error_state: Optional[ErrorState] = None

    clause_ids = {c.clause_id for c in clauses}
    evidence_ids = store.evidence_ids()
    covered = _incident_covered(store, claim)

    def cite(*ids: str) -> None:
        """Only cite identifiers that actually exist (defense in depth:
        validate_citations still rejects anything that slips through)."""
        for i in ids:
            if not i:
                continue
            ok = i in evidence_ids or (i in clause_ids)
            if ok and i not in citations:
                citations.append(i)

    # --- hard gates ---------------------------------------------------------
    if not store.evidences:
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            citations=[], confidence=0.0, needs_human_review=True,
            explanation="Aucune preuve exploitable: dossier a examiner manuellement.",
            error_state=ErrorState.EXTRACTION_FAILED,
            review_reasons=["empty_evidence_store"],
        )

    # Fraud band dominates routing: high fraud -> fraud review, never auto-approve
    if band == "high":
        cite("C-04")
        if covered is not False:
            cite("C-01")
        cite(*[e.evidence_id for e in store.evidences[:8]])
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.UNDETERMINED,
            route=Route.FRAUD_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=citations, confidence=0.4, needs_human_review=True,
            explanation=(
                "Signaux de fraude eleves detectes. Le dossier est transmis "
                "en revue fraude conformement a la clause C-04; aucun accuse "
                "automatique n'est formule."
            ),
            review_reasons=[s["name"] for s in (fraud.details if fraud else [])],
        )

    # --- coverage decision ---------------------------------------------------
    if covered is False:
        cite("C-02")
        cite("ev-form-incident-type")
        cite("ev-contract-coverages")
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.NOT_COVERED,
            route=Route.AUTOMATIC, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=[c for c in citations if c], confidence=0.85,
            needs_human_review=False,
            explanation=(
                "Le type de sinistre declare n'est pas couvert par la police "
                "(exclusion C-02). Decision automatique de non-prise en charge."
            ),
        )

    # --- evidence completeness (clause C-03) ---------------------------------
    missing_reasons: List[str] = []
    if not _has_doc_evidence(store):
        missing_reasons.append("aucun document/devis exploitable")
    if claim.attachments and any(a.type == "image" for a in claim.attachments) \
            and not _has_analyzed_image(store):
        missing_reasons.append("aucune image de dommage exploitable")
    if missing_reasons:
        cite("C-03")
        cite("ev-form-incident-description")
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=[c for c in citations if c], confidence=0.5,
            needs_human_review=True,
            explanation=(
                "Pieces justificatives insuffisantes ("
                + "; ".join(missing_reasons)
                + "). La clause C-03 impose une revue humaine."
            ),
            review_reasons=missing_reasons,
        )

    # --- policy window (clause C-01 condition) --------------------------------
    window_issue = any(
        i.startswith("incident_before_policy") or i.startswith("incident_after_policy")
        for i in consistency.issues
    )
    if window_issue:
        cite("C-01")
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.NOT_COVERED,
            route=Route.AUTOMATIC, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            citations=[c for c in citations if c], confidence=0.8,
            needs_human_review=False,
            explanation=(
                "L'incident est hors de la periode de validite de la police; "
                "la clause C-01 n'est pas remplie."
            ),
        )

    # --- medium fraud band or ambiguity -> human review ----------------------
    if band == "review" or consistency.status.value == "inconsistent":
        cite("C-03", "C-04")
        cite(*[e.evidence_id for e in store.evidences[:8]])
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=[c for c in citations if c], confidence=0.45,
            needs_human_review=True,
            explanation=(
                "Riskes ou contradictions intermediaires: revue humaine requise "
                "avant decision (C-03/C-04)."
            ),
            review_reasons=list(consistency.issues) + [s["name"] for s in (fraud.details if fraud else [])],
        )

    # --- covered ---------------------------------------------------------------
    if covered is None:
        # Cannot determine coverage -> human review rather than guessing
        cite("C-03")
        return DecisionOutput(
            claim_id=claim.claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            citations=[c for c in citations if c], confidence=0.4,
            needs_human_review=True,
            explanation="Couverture non determinable avec les elements disponibles.",
            review_reasons=["coverage_undetermined"],
        )

    doc_amount = _first_amount(store, "pdf")
    form_amount = _first_amount(store, "form")
    base_amount = doc_amount if doc_amount is not None else form_amount
    deductible = _deductible(store, claim)
    eligible = max(0.0, (base_amount or 0.0) - deductible) if base_amount is not None else None

    cite("C-01", "C-05")
    cite("ev-form-incident-date")
    if doc_amount is not None:
        cite(next(
            (e.evidence_id for e in store.evidences
             if e.source_type.value == "pdf" and "amount_eur" in e.attributes),
            "",
        ))
    cite("ev-contract-coverages")
    cite("ev-contract-deductible")

    amount_txt = f"{eligible:g} EUR" if eligible is not None else "non calcule"
    explanation = (
        f"Sinistre couvert (C-01). Montant eligible : {amount_txt} "
        f"(devis {base_amount:g} EUR - franchise {deductible:g} EUR, C-05)."
        if base_amount is not None else
        "Sinistre couvert (C-01); montant eligible a confirmer par le gestionnaire."
    )

    if use_llm:
        from .agents import llm
        prompt = (
            "Rewrite this insurance claim decision explanation in fluent French, "
            "one or two sentences, keeping all numbers and clause references exact. "
            f"Decision: {explanation}"
        )
        polished = llm.generate_text(prompt)
        if polished:
            explanation = polished.strip()

    return DecisionOutput(
        claim_id=claim.claim_id, decision=Decision.COVERED,
        route=Route.AUTOMATIC, fraud_score=score,
        fraud_signals=fraud.signals if fraud else [],
        fraud_details=fraud.details if fraud else [],
        eligible_amount_eur=eligible,
        citations=[c for c in citations if c], confidence=0.9,
        needs_human_review=False, explanation=explanation,
    )
