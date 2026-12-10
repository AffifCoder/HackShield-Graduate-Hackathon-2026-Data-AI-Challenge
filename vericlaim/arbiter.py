"""Blind arbiter: produces the coverage decision.

Receives ONLY the claim_id, the EvidenceStore and the parsed contract
clauses - never raw claim files or attachments (ARCHITECTURE.md frontier).
Every fact it reasons over is citable evidence. Decision rules are
deterministic; Gemini may polish the explanation text.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import fraud as fraud_mod
from .schemas import (
    Clause, Decision, DecisionOutput, ErrorState,
    EvidenceStore, Route, attachment_status,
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

# Guard conditions (review_reasons values) that block an automatic route
POLICY_NOT_FOUND = "policy_not_found"
CONTRACT_UNAVAILABLE = "contract_unavailable"
INCIDENT_TYPE_MISSING = "incident_type_missing"
PERIL_UNKNOWN = "peril_unknown"
CITATIONS_INSUFFICIENT = "citations_insufficient"


def _ev_attr(store: EvidenceStore, evidence_id: str, key: str) -> Any:
    e = store.get(evidence_id)
    return e.attributes.get(key) if e else None


def _first_amount(store: EvidenceStore, source: str) -> Optional[float]:
    for e in store.evidences:
        if e.source_type.value == source and "amount_eur" in e.attributes:
            return e.attributes["amount_eur"]
    return None


def _incident_type(store: EvidenceStore) -> str:
    return str(_ev_attr(store, "ev-form-incident-type", "incident_type") or "").lower()


def _has_doc_evidence(store: EvidenceStore) -> bool:
    return any(e.source_type.value == "pdf" and not attachment_status(e)
               for e in store.evidences)


def _has_description(store: EvidenceStore) -> bool:
    """The form agent writes ev-form-incident-description only for a non-empty
    description."""
    text = _ev_attr(store, "ev-form-incident-description", "description")
    return bool(str(text or "").strip())


def _has_analyzed_image(store: EvidenceStore) -> bool:
    return any(
        e.source_type.value == "image" and e.attributes.get("analysis") != "unavailable"
        and not attachment_status(e)
        for e in store.evidences
    )


def _attachment_problems(store: EvidenceStore) -> list:
    """Evidences recording a missing / unreadable / unsupported / unextracted
    attachment."""
    return [e for e in store.evidences if attachment_status(e)]


def _attachment_error_state(problems) -> Optional[ErrorState]:
    """Cause-based mapping to the ARCHITECTURE.md minimal error states:
    - invalid_input: incomplete dossier (declared piece absent) or
      unsupported file type;
    - extraction_failed: the file exists but cannot be read/parsed;
    - low_quality: the file parses but has no usable content.
    The earliest-stage cause wins."""
    statuses = {attachment_status(e) for e in problems}
    if statuses & {"missing", "unsupported"}:
        return ErrorState.INVALID_INPUT
    if statuses & {"extraction_failed", "unreadable"}:
        return ErrorState.EXTRACTION_FAILED
    if "low_quality" in statuses:
        return ErrorState.LOW_QUALITY
    return None


def _declared_attachment_types(store: EvidenceStore) -> List[str]:
    ev = store.get("ev-form-attachments")
    if not ev:
        return []
    return [str(a.get("type")) for a in ev.attributes.get("attachments", [])]


def _coverages(store: EvidenceStore) -> List[str]:
    """Coverage list from contract evidence, else free-text form declaration."""
    ev = store.get("ev-contract-coverages")
    if ev and isinstance(ev.attributes.get("coverages"), list):
        return [str(c) for c in ev.attributes["coverages"]]
    cov = _ev_attr(store, "ev-form-policy-coverage", "coverage")
    return [str(cov)] if cov else []


def _is_excluded_peril(store: EvidenceStore) -> bool:
    itype = _incident_type(store)
    return itype in _EXCLUDED_TYPES or "mechanical" in itype or "failure" in itype


def _incident_covered(store: EvidenceStore) -> Optional[bool]:
    """Return True/False when coverage can be decided, None when unknown."""
    itype = _incident_type(store)
    coverages = _coverages(store)
    if not coverages:
        return None
    cov_text = " ".join(coverages).lower()

    if itype in _EXCLUDED_TYPES or "mechanical" in itype or "failure" in itype:
        return False
    required = _INCIDENT_TO_COVERAGE.get(itype)
    if required is None:
        # Unknown incident type: covered only if some damage coverage exists
        return any(k in cov_text for k in ("collision", "damage", "dommage"))
    return required in cov_text or any(
        k in cov_text for k in ("collision", "damage", "dommage", "tous"))


def _known_peril(store: EvidenceStore) -> bool:
    """True when the declared incident type maps to a peril the rules know:
    either a covered peril (_INCIDENT_TO_COVERAGE) or an excluded one (the
    same exclusion test _incident_covered applies)."""
    itype = _incident_type(store)
    if not itype:
        return False
    return (
        itype in _INCIDENT_TO_COVERAGE
        or itype in _EXCLUDED_TYPES
        or "mechanical" in itype
        or "failure" in itype
    )


def _failed_auto_conditions(
    store: EvidenceStore, clauses: List[Clause], citations: List[str]
) -> List[tuple]:
    """Conditions that forbid an automatic route, as
    (review_reason, supporting_evidence_ids, explanation_fragment).
    Attachment problems are handled (named, cited) by decide() itself and
    are therefore reported here with an empty reason."""
    failed: List[tuple] = []
    problems = _attachment_problems(store)
    if problems:
        failed.append(("", [e.evidence_id for e in problems],
                       "piece(s) jointe(s) inexploitable(s)"))
    policy_ev = store.get("ev-form-policy-id")
    if store.get("ev-contract-coverages") is None:
        pid = policy_ev.attributes.get("policy_id") if policy_ev else None
        failed.append((
            POLICY_NOT_FOUND,
            [policy_ev.evidence_id] if policy_ev else [],
            f"police {pid} introuvable dans le referentiel des polices"
            if pid else "aucune police declaree",
        ))
    if not clauses:
        anchor = store.get("ev-contract-coverages") or policy_ev
        failed.append((
            CONTRACT_UNAVAILABLE,
            [anchor.evidence_id] if anchor else [],
            "contrat sans clause exploitable",
        ))
    itype = _incident_type(store)
    if not itype:
        failed.append((INCIDENT_TYPE_MISSING, [], "type de sinistre non declare"))
    elif not _known_peril(store):
        failed.append((
            PERIL_UNKNOWN, ["ev-form-incident-type"],
            f"type de sinistre '{itype}' non reconnu par les regles",
        ))
    if not failed and not (
        any(c.startswith("C-") for c in citations)
        and any(c.startswith("ev-") for c in citations)
    ):
        failed.append((CITATIONS_INSUFFICIENT, [],
                       "citations insuffisantes (clause et preuve requises)"))
    return failed


def _can_auto_decide(
    store: EvidenceStore, clauses: List[Clause], citations: List[str]
) -> bool:
    """Safety guard: an automatic route is allowed only if ALL hold:
      - no declared attachment is missing, unreadable, unsupported or unusable,
      - the policy was found (``ev-contract-coverages`` in the store),
      - the contract yielded at least one clause,
      - the incident type is declared and maps to a known peril,
      - citations include >= 1 clause id and >= 1 evidence id.
    """
    return not _failed_auto_conditions(store, clauses, citations)


def _deductible(store: EvidenceStore) -> float:
    d = _ev_attr(store, "ev-contract-deductible", "deductible_eur")
    if d is None:
        d = _ev_attr(store, "ev-form-deductible", "deductible_eur")
    try:
        return float(d or 0.0)
    except (TypeError, ValueError):
        return 0.0


def decide(
    store: EvidenceStore,
    claim_id: str,
    clauses: List[Clause],
    use_llm: bool = False,
) -> DecisionOutput:
    """Arbitrate a claim using only the EvidenceStore + clauses.

    ``claim_id`` is a plain string: no raw claim data reaches this function.
    Attachment problems recorded in the store are surfaced on the decision:
    cited, listed in review_reasons, and mapped to an error_state.
    """
    out = _decide_core(store, claim_id, clauses, use_llm)
    problems = _attachment_problems(store)
    if not problems:
        return _default_review_state(out)
    update = {}
    if out.route == Route.AUTOMATIC:  # unreachable: _can_auto_decide blocks it
        update = {"route": Route.HUMAN_REVIEW, "decision": Decision.UNDETERMINED}
    cites = list(out.citations)
    for e in problems:
        if e.evidence_id not in cites:
            cites.append(e.evidence_id)
    reasons = list(out.review_reasons) + [
        f"attachment_{attachment_status(e)}:{e.attributes.get('path')}" for e in problems
    ]
    return _default_review_state(out.model_copy(update={
        "citations": cites,
        "review_reasons": reasons,
        "error_state": out.error_state or _attachment_error_state(problems),
        "needs_human_review": True,
        **update,
    }))


def _default_review_state(out: DecisionOutput) -> DecisionOutput:
    """ARCHITECTURE.md: ``needs_human_review`` is the error state of any
    non-automatic outcome that has no more specific state."""
    if out.route != Route.AUTOMATIC and out.error_state is None:
        return out.model_copy(update={"error_state": ErrorState.NEEDS_HUMAN_REVIEW})
    return out


def _decide_core(
    store: EvidenceStore,
    claim_id: str,
    clauses: List[Clause],
    use_llm: bool = False,
) -> DecisionOutput:
    """Rule cascade (see decide())."""
    fraud = store.fraud
    consistency = store.consistency
    score = fraud.score if fraud else 0.0
    band = fraud_mod.band(score)
    citations: List[str] = []
    review_reasons: List[str] = []
    error_state: Optional[ErrorState] = None

    clause_ids = {c.clause_id for c in clauses}
    evidence_ids = store.evidence_ids()
    covered = _incident_covered(store)

    def cite(*ids: str) -> None:
        """Only cite identifiers that actually exist (defense in depth:
        validate_citations still rejects anything that slips through)."""
        for i in ids:
            if not i:
                continue
            ok = i in evidence_ids or (i in clause_ids)
            if ok and i not in citations:
                citations.append(i)

    def guarded(out: DecisionOutput) -> DecisionOutput:
        """Apply _can_auto_decide before any automatic route; unchanged
        when the guard passes."""
        if out.route != Route.AUTOMATIC:
            return out
        failed = _failed_auto_conditions(store, clauses, out.citations)
        if not failed:
            return out
        # Cite ONLY C-03 and the evidence behind each failed condition; the
        # blocked approval's citations (C-01, C-05, amounts...) are dropped.
        cites: List[str] = []
        for i in ["C-03"] + [eid for _, ids, _ in failed for eid in ids]:
            if (i in evidence_ids or i in clause_ids) and i not in cites:
                cites.append(i)
        return DecisionOutput(
            claim_id=claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=cites, confidence=0.4, needs_human_review=True,
            explanation=(
                "Decision automatique impossible : "
                + "; ".join(text for _, _, text in failed)
                + ". Revue humaine requise (C-03)."
            ),
            review_reasons=[reason for reason, _, _ in failed if reason],
        )

    # --- hard gates ---------------------------------------------------------
    if not store.evidences:
        return DecisionOutput(
            claim_id=claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            citations=[], confidence=0.0, needs_human_review=True,
            explanation="Aucune preuve exploitable: dossier a examiner manuellement.",
            error_state=ErrorState.EXTRACTION_FAILED,
            review_reasons=["empty_evidence_store"],
        )

    # Fraud dominates routing, never auto-approve. Two triggers:
    #  - a high fraud score;
    #  - a material contradiction (declared date / damage description / repair
    #    estimate), which C-04 says "require[s] a fraud review" on its own.
    details = fraud.details if fraud else []
    material = [s for s in details if s.get("material")]
    if band == "high" or material:
        cite("C-04")
        if covered is not False:
            cite("C-01")
        for s in material:
            cite(*s.get("evidence_ids", []))
        cite(*[e.evidence_id for e in store.evidences[:8]])
        if band == "high":
            why = "Signaux de fraude eleves detectes."
        else:
            why = ("Contradiction materielle detectee ("
                   + "; ".join(s["explanation"] for s in material) + ").")
        return DecisionOutput(
            claim_id=claim_id, decision=Decision.UNDETERMINED,
            route=Route.FRAUD_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=details,
            citations=citations, confidence=0.4, needs_human_review=True,
            explanation=(
                why + " Le dossier est transmis en revue fraude conformement "
                "a la clause C-04; un signal n'est pas une preuve de fraude et "
                "aucune accusation automatique n'est formulee."
            ),
            review_reasons=[s["name"] for s in details],
        )

    # --- coverage decision ---------------------------------------------------
    if covered is False:
        # Cite the clause that matches the actual reason: C-02 excludes
        # mechanical failure; a collision on a policy without collision
        # coverage fails the C-01 condition instead.
        if _is_excluded_peril(store):
            cite("C-02")
            reason = ("Le type de sinistre declare est exclu de la garantie "
                      "(exclusion C-02).")
        else:
            cite("C-01")
            reason = ("La police ne comporte pas la garantie correspondant au "
                      "sinistre declare (condition de la clause C-01 non remplie).")
        cite("ev-form-incident-type")
        cite("ev-contract-coverages")
        return guarded(DecisionOutput(
            claim_id=claim_id, decision=Decision.NOT_COVERED,
            route=Route.AUTOMATIC, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=[c for c in citations if c], confidence=0.85,
            needs_human_review=False,
            explanation=reason + " Decision automatique de non-prise en charge.",
        ))

    # --- evidence completeness (clause C-03) ---------------------------------
    # C-03: "The claimant must provide a description of the incident and
    # reasonable evidence of the damage."
    missing_reasons: List[str] = []
    if not _has_description(store):
        missing_reasons.append("description de l'incident absente")
        cite("ev-form-incident-type", "ev-form-incident-date")
    if not _has_doc_evidence(store):
        missing_reasons.append("aucun document/devis exploitable")
    declared_types = _declared_attachment_types(store)
    images_declared = "image" in declared_types
    if images_declared and not _has_analyzed_image(store):
        causes = {e.attributes.get("unavailable_reason") for e in store.evidences
                  if e.source_type.value == "image"}
        if "model_unavailable" in causes:
            missing_reasons.append("aucune image de dommage exploitable (modele de vision indisponible)")
        elif "invalid_model_output" in causes:
            missing_reasons.append("aucune image de dommage exploitable (sortie du modele de vision rejetee)")
        else:
            missing_reasons.append("aucune image de dommage exploitable")
        cite(*[e.evidence_id for e in store.evidences if e.source_type.value == "image"])
    if missing_reasons:
        cite("C-03")
        cite("ev-form-incident-description")
        return DecisionOutput(
            claim_id=claim_id, decision=Decision.UNDETERMINED,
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
        cite("ev-form-incident-date", "ev-contract-effective-window")
        return guarded(DecisionOutput(
            claim_id=claim_id, decision=Decision.NOT_COVERED,
            route=Route.AUTOMATIC, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            citations=[c for c in citations if c], confidence=0.8,
            needs_human_review=False,
            explanation=(
                "L'incident est hors de la periode de validite de la police; "
                "la clause C-01 n'est pas remplie."
            ),
        ))

    # --- medium fraud band or ambiguity -> human review ----------------------
    if band == "review" or consistency.status.value == "inconsistent":
        cite("C-03", "C-04")
        for s in (fraud.details if fraud else []):  # the evidence behind each signal
            cite(*s.get("evidence_ids", []))
        cite(*[e.evidence_id for e in store.evidences[:8]])
        return DecisionOutput(
            claim_id=claim_id, decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW, fraud_score=score,
            fraud_signals=fraud.signals if fraud else [],
            fraud_details=fraud.details if fraud else [],
            citations=[c for c in citations if c], confidence=0.45,
            needs_human_review=True,
            explanation=(
                "Risques ou contradictions intermediaires ("
                + ("; ".join(s["explanation"] for s in (fraud.details if fraud else []))
                   or ", ".join(consistency.issues) or "a verifier")
                + ") : revue humaine requise avant decision (C-03/C-04)."
            ),
            review_reasons=list(consistency.issues) + [s["name"] for s in (fraud.details if fraud else [])],
        )

    # --- covered ---------------------------------------------------------------
    if covered is None:
        # Cannot determine coverage -> human review rather than guessing
        cite("C-03")
        return DecisionOutput(
            claim_id=claim_id, decision=Decision.UNDETERMINED,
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
    deductible = _deductible(store)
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

    if use_llm and _can_auto_decide(store, clauses, [c for c in citations if c]):
        from .agents import llm
        prompt = (
            "Rewrite this insurance claim decision explanation in fluent French, "
            "one or two sentences, keeping all numbers and clause references exact. "
            f"Decision: {explanation}"
        )
        polished = llm.generate_text(prompt)
        if polished:
            explanation = polished.strip()

    return guarded(DecisionOutput(
        claim_id=claim_id, decision=Decision.COVERED,
        route=Route.AUTOMATIC, fraud_score=score,
        fraud_signals=fraud.signals if fraud else [],
        fraud_details=fraud.details if fraud else [],
        eligible_amount_eur=eligible,
        citations=[c for c in citations if c], confidence=0.9,
        needs_human_review=False, explanation=explanation,
    ))
