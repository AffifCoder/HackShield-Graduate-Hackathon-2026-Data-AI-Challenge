"""Consistency checker: cross-validates evidence across modalities.

Compares the claim form against document and image evidence: dates,
amounts, incident type vs observed damage, and missing pieces. Produces
a structured report consumed by the fraud scorer and the arbiter.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from .schemas import ClaimInput, ConsistencyReport, ConsistencyStatus, Evidence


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


def _attr(evidences: List[Evidence], key: str) -> List[Any]:
    return [e.attributes[key] for e in evidences if key in e.attributes]


def check(
    claim: ClaimInput,
    evidences: List[Evidence],
    policy: Optional[Dict[str, Any]] = None,
    attachment_issues: Optional[List] = None,
) -> ConsistencyReport:
    issues: List[str] = []
    status = ConsistencyStatus.CONSISTENT

    def bump() -> None:
        nonlocal status
        if status == ConsistencyStatus.CONSISTENT:
            status = ConsistencyStatus.AMBIGUOUS

    def hard() -> None:
        nonlocal status
        status = ConsistencyStatus.INCONSISTENT

    inc = claim.incident

    # --- dates -------------------------------------------------------------
    incident_date = _parse_date(inc.date)
    declared_date = _parse_date(claim.declared_at)
    doc_dates = [d for d in (_parse_date(str(v)) for v in _attr(evidences, "document_date")) if d]

    if incident_date and declared_date and incident_date > declared_date:
        hard()
        issues.append("incident_date_after_declaration")
    if incident_date and declared_date:
        delay = (declared_date - incident_date).days
        if delay > 30:
            bump()
            issues.append(f"late_declaration_{delay}d")
    for dd in doc_dates:
        if incident_date and dd < incident_date:
            hard()
            issues.append("document_predates_incident")

    # --- amounts -----------------------------------------------------------
    # form evidence uses amount_eur too; distinguish by source_type
    form_amt = next(
        (e.attributes["amount_eur"] for e in evidences
         if e.source_type.value == "form" and "amount_eur" in e.attributes),
        None,
    )
    doc_amts = [
        e.attributes["amount_eur"] for e in evidences
        if e.source_type.value in ("pdf", "document") and "amount_eur" in e.attributes
    ]
    if form_amt is not None and doc_amts:
        doc_amt = doc_amts[0]
        if doc_amt > 0:
            rel = abs(form_amt - doc_amt) / doc_amt
            if rel > 0.20:
                hard()
                issues.append(f"amount_mismatch_form_{form_amt}_doc_{doc_amt}")

    # --- incident type vs observed damage ----------------------------------
    itype = (inc.type or "").lower()
    image_evs = [e for e in evidences if e.source_type.value == "image"]
    damage_seen = any(
        e.attributes.get("severity") not in (None, "none", "unknown")
        for e in image_evs
    )
    if itype in ("mechanical_failure", "breakdown", "panne") and damage_seen:
        bump()
        issues.append("damage_observed_but_mechanical_failure_declared")

    # --- missing / unusable pieces -----------------------------------------
    if attachment_issues:
        bad = [i for i in attachment_issues if i.status != "ok"]
        if bad:
            bump()
            issues.append(f"attachment_problems:{len(bad)}")
    image_ok = any(
        e.source_type.value == "image" and e.attributes.get("analysis") != "unavailable"
        and not e.attributes.get("attachment_status")
        for e in evidences
    )
    has_images = any(a.type == "image" for a in claim.attachments)
    if has_images and not image_ok:
        bump()
        issues.append("images_not_analyzed")

    # --- policy window -----------------------------------------------------
    if policy and incident_date:
        try:
            eff_from = _parse_date(policy.get("effective_from"))
            eff_to = _parse_date(policy.get("effective_to"))
            if eff_from and incident_date < eff_from:
                hard()
                issues.append("incident_before_policy_start")
            if eff_to and incident_date > eff_to:
                hard()
                issues.append("incident_after_policy_end")
        except Exception:
            pass

    return ConsistencyReport(status=status, issues=issues)
