"""EvidenceStore construction and citation validation.

The EvidenceStore is the only interface between specialists and the arbiter.
Every decision citation must resolve to an existing evidence_id or a clause
id that exists in the contract; anything else is rejected as
``citation_invalid``.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Set

from .schemas import Clause, ConsistencyReport, DecisionOutput, Evidence, EvidenceStore, FraudReport

CLAUSE_ID_RE = re.compile(r"^C-\d+$")

# Markers returned by validate_citations for structural (not per-id) failures
EMPTY_CITATIONS = "<empty-citations>"
NO_EVIDENCE_CITATION = "<no-evidence-citation>"


class DuplicateEvidenceError(ValueError):
    pass


class EvidenceStoreBuilder:
    def __init__(self, claim_id: str, domain: str = "auto"):
        self._store = EvidenceStore(claim_id=claim_id, domain=domain)
        self._seen: Set[str] = set()

    def add(self, evidence: Evidence) -> Evidence:
        if evidence.evidence_id in self._seen:
            raise DuplicateEvidenceError(
                f"duplicate evidence_id: {evidence.evidence_id}"
            )
        self._seen.add(evidence.evidence_id)
        self._store.evidences.append(evidence)
        return evidence

    def add_many(self, evidences: Iterable[Evidence]) -> None:
        for e in evidences:
            self.add(e)

    def set_fraud(self, fraud: FraudReport) -> None:
        self._store.fraud = fraud

    def set_consistency(self, report: ConsistencyReport) -> None:
        self._store.consistency = report

    def build(self) -> EvidenceStore:
        return self._store


def validate_store(store: EvidenceStore) -> List[str]:
    """Structural checks beyond pydantic validation."""
    problems: List[str] = []
    ids = [e.evidence_id for e in store.evidences]
    if len(ids) != len(set(ids)):
        problems.append("duplicate evidence_id values present")
    if not store.evidences:
        problems.append("evidence store is empty")
    for e in store.evidences:
        if not e.claim or not e.claim.strip():
            problems.append(f"{e.evidence_id}: empty claim text")
    return problems


def validate_citations(
    decision: DecisionOutput,
    store: EvidenceStore,
    clauses: Optional[Iterable[Clause]] = None,
) -> List[str]:
    """Return the list of citations that do not resolve.

    A citation is valid if it is:
      - an existing evidence_id in the store, or
      - a clause id (``C-XX``) present in ``clauses`` (when provided).

    The citation list as a whole is also rejected when it is empty
    (``EMPTY_CITATIONS``) or contains no ``ev-`` evidence id
    (``NO_EVIDENCE_CITATION``): a decision must rest on evidence.
    """
    if not decision.citations:
        return [EMPTY_CITATIONS]
    valid_evidence = store.evidence_ids()
    # clauses=None means "contract unavailable, skip clause checks";
    # an empty list means "no valid clauses exist".
    valid_clauses = {c.clause_id for c in clauses} if clauses is not None else None
    invalid: List[str] = []
    for cid in decision.citations:
        if cid in valid_evidence:
            continue
        if CLAUSE_ID_RE.match(cid) and (valid_clauses is None or cid in valid_clauses):
            continue
        invalid.append(cid)
    if not any(c.startswith("ev-") for c in decision.citations):
        invalid.append(NO_EVIDENCE_CITATION)
    return invalid


def store_to_dict(store: EvidenceStore) -> dict:
    return store.model_dump(mode="json")


def store_from_dict(data: dict) -> EvidenceStore:
    return EvidenceStore.model_validate(data)
