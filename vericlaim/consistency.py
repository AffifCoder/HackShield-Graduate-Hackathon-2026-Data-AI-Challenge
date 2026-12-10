"""Consistency checker: cross-validates evidence across modalities.

Compares the claim form against document and image evidence: dates,
amounts, incident type vs observed damage, and missing pieces. Produces
a structured report consumed by the fraud scorer and the arbiter.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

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


# --- damage location (zone) ---------------------------------------------------
# A zone is reduced to an "end" of the car (front / rear) and a "side"
# (left / right). Doors and wings are side parts: "portiere AVANT gauche" is
# on the left side, not at the front. "marche arriere" means reversing.
_SIDE_PART_RE = re.compile(
    r"\b(?:portiere|porte|aile|retroviseur|bas de caisse|door|wing|mirror)"
    r"(?:\s+(?:avant|arriere|front|rear))?(?:\s+(?:gauche|droite|left|right))?")
_NOT_A_ZONE_RE = re.compile(
    r"\bmarche\s+arriere\b|\ben\s+reculant\b|\breversing\b"
    # directions and lanes say where the car went, not where it was hit
    r"|\btourn\w*\s+(?:a|sur\s+la)\s+(?:droite|gauche)\b|\bturn\w*\s+(?:left|right)\b"
    r"|\b(?:voie|file)\s+de\s+(?:droite|gauche)\b|\b(?:right|left)\s+lane\b"
    r"|\bserr\w*\s+a\s+(?:droite|gauche)\b|\bvir\w*\s+a\s+(?:droite|gauche)\b")
_FRONT_RE = re.compile(
    r"\bpare[- ]?chocs?\s+avant\b|\bcapot\b|\bcalandre\b|\bpare[- ]?brise\b|\bphares?\b"
    r"|\bfrontale?s?\b|\bl'avant\b|\ba l'avant\b|\bavant du vehicule\b|\bde face\b|\bface avant\b"
    r"|\bfront\b|\bhood\b|\bbonnet\b|\bwindshield\b|\bheadlights?\b|\bhead-on\b")
_REAR_RE = re.compile(
    r"\bpare[- ]?chocs?\s+arriere\b|\bcoffre\b|\bhayon\b|\bfeux?\s+arriere\b|\blunette\s+arriere\b"
    r"|\bl'arriere\b|\ba l'arriere\b|\barriere du vehicule\b|\bderriere\b"
    r"|\brear\b|\btrunk\b|\bboot\b|\btailgate\b|\bbehind\b")
# Cars in France drive on the right: the driver sits on the LEFT.
_LEFT_RE = re.compile(r"\bgauche\b|\bleft\b|\bcote\s+conducteur\b|\bdriver'?s?\s+side\b")
_RIGHT_RE = re.compile(r"\bdroite\b|\bright\b|\bcote\s+passager\b|\bpassenger'?s?\s+side\b")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower().replace("’", "'"))


def zone_of(text: Optional[str]) -> Tuple[Set[str], Set[str]]:
    """(ends, sides) named in a free-text zone or description."""
    t = _NOT_A_ZONE_RE.sub(" ", _norm(text or ""))
    sides: Set[str] = set()
    if _LEFT_RE.search(t):
        sides.add("left")
    if _RIGHT_RE.search(t):
        sides.add("right")
    t_ends = _SIDE_PART_RE.sub(" ", t)  # door / wing words say nothing about the end
    ends: Set[str] = set()
    if _FRONT_RE.search(t_ends):
        ends.add("front")
    if _REAR_RE.search(t_ends):
        ends.add("rear")
    return ends, sides


def zone_contradictions(description: Optional[str], evidences: List[Evidence]) -> List[str]:
    """Evidence ids whose damage zone contradicts the declared description:
    the description names only one end (or side) and the repair estimate or a
    photo showing damage names only the other one. Silent when either side is
    vague, so a missing zone never counts as a contradiction."""
    d_ends, d_sides = zone_of(description)
    if not d_ends and not d_sides:
        return []
    out = []
    for e in evidences:
        src = e.source_type.value
        zone = e.attributes.get("zone")
        if not zone or src not in ("pdf", "document", "image"):
            continue
        if src == "image" and e.attributes.get("severity") in (None, "none", "unknown"):
            continue  # a photo without visible damage locates nothing
        z_ends, z_sides = zone_of(str(zone))
        if _zones_conflict(d_ends, d_sides, z_ends, z_sides):
            out.append(e.evidence_id)
    return out


def _zones_conflict(a_ends, a_sides, b_ends, b_sides) -> bool:
    """Both name exactly one end (or one side) and they differ."""
    return (len(a_ends) == 1 and len(b_ends) == 1 and a_ends != b_ends) or \
           (len(a_sides) == 1 and len(b_sides) == 1 and a_sides != b_sides)


def audio_zone_contradictions(description: Optional[str], evidences: List[Evidence]) -> List[str]:
    """Evidence ids involved when the zone the caller names in a call
    transcript contradicts the written description, the estimate or a photo
    showing damage. Same rule as :func:`zone_contradictions`: silent when
    either side is vague."""
    calls = [e for e in evidences
             if e.source_type.value == "audio" and ("stated_ends" in e.attributes
                                                    or "stated_sides" in e.attributes)]
    if not calls:
        return []
    others = []  # (evidence_id, ends, sides)
    d_ends, d_sides = zone_of(description)
    if d_ends or d_sides:
        others.append(("ev-form-incident-description", d_ends, d_sides))
    for e in evidences:
        src = e.source_type.value
        zone = e.attributes.get("zone")
        if not zone or src not in ("pdf", "document", "image"):
            continue
        if src == "image" and e.attributes.get("severity") in (None, "none", "unknown"):
            continue
        others.append((e.evidence_id, *zone_of(str(zone))))
    out: List[str] = []
    for c in calls:
        a_ends = set(c.attributes.get("stated_ends") or [])
        a_sides = set(c.attributes.get("stated_sides") or [])
        hits = [oid for oid, o_ends, o_sides in others
                if _zones_conflict(a_ends, a_sides, o_ends, o_sides)]
        if hits:
            out += [c.evidence_id] + [h for h in hits if h not in out]
    return out


def audio_date_contradictions(incident_date: Optional[str], evidences: List[Evidence]) -> List[str]:
    """Audio evidence ids whose stated date is more than one day away from the
    declared incident date (one day of slack for a call about "last night")."""
    inc = _parse_date(incident_date)
    if not inc:
        return []
    out = []
    for e in evidences:
        if e.source_type.value != "audio":
            continue
        stated = _parse_date(e.attributes.get("stated_date"))
        if stated and abs((stated - inc).days) > 1:
            out.append(e.evidence_id)
    return out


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

    # --- declared damage location vs estimate / photos (clause C-04) ---------
    if zone_contradictions(inc.description, evidences):
        hard()
        issues.append("zone_contradiction")

    # --- what the caller said on the phone vs the written claim (C-04) -------
    if audio_zone_contradictions(inc.description, evidences):
        hard()
        issues.append("audio_zone_contradiction")
    if audio_date_contradictions(inc.date, evidences):
        hard()
        issues.append("audio_date_contradiction")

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
