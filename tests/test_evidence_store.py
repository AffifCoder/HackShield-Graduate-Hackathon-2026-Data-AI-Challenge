import pytest

from vericlaim.evidence_store import (
    EMPTY_CITATIONS, NO_EVIDENCE_CITATION,
    DuplicateEvidenceError, EvidenceStoreBuilder, validate_citations,
)
from vericlaim.schemas import Clause, Decision, DecisionOutput, Evidence, Route


def _ev(eid="ev-test-one"):
    return Evidence(evidence_id=eid, source_type="form", claim="c", confidence=0.9)


def test_builder_rejects_duplicate_ids():
    b = EvidenceStoreBuilder("CLM-X")
    b.add(_ev())
    with pytest.raises(DuplicateEvidenceError):
        b.add(_ev())


def test_builder_produces_valid_store():
    b = EvidenceStoreBuilder("CLM-X")
    b.add(_ev())
    store = b.build()
    assert store.claim_id == "CLM-X"
    assert store.evidence_ids() == {"ev-test-one"}


def _decision(citations):
    return DecisionOutput(
        claim_id="CLM-X", decision=Decision.COVERED, route=Route.AUTOMATIC,
        fraud_score=0.1, citations=citations, confidence=0.9,
    )


def test_citations_must_resolve():
    b = EvidenceStoreBuilder("CLM-X")
    b.add(_ev("ev-real-one"))
    store = b.build()
    clauses = [Clause(clause_id="C-01", title="t", text="x")]

    assert validate_citations(_decision(["ev-real-one", "C-01"]), store, clauses) == []
    assert validate_citations(_decision(["ev-fake", "C-99"]), store, clauses) == [
        "ev-fake", "C-99",
    ]
    # clause ids are rejected when the clause set is provided but lacks them
    assert validate_citations(_decision(["ev-real-one", "C-01"]), store, []) == ["C-01"]
    # clauses=None disables clause checking (contract unavailable)
    assert validate_citations(_decision(["ev-real-one", "C-01"]), store, None) == []


def test_empty_or_evidence_free_citations_rejected():
    b = EvidenceStoreBuilder("CLM-X")
    b.add(_ev("ev-real-one"))
    store = b.build()
    clauses = [Clause(clause_id="C-01", title="t", text="x")]
    assert validate_citations(_decision([]), store, clauses) == [EMPTY_CITATIONS]
    assert validate_citations(_decision(["C-01"]), store, clauses) == [NO_EVIDENCE_CITATION]
