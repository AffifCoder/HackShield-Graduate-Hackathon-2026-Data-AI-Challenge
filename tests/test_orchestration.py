"""Orchestrator behaviour: citation retry and parallel specialist agents.

ARCHITECTURE.md: the coordinator is code and owns the retries; an invalid
output is "rejected and regenerated" (project sheet) and stays observable.
BRIEF.md (advanced level): parallel orchestration.
"""

import time
from pathlib import Path

import pytest

from vericlaim import arbiter, orchestrator
from vericlaim.agents import document_agent, image_agent, llm
from vericlaim.schemas import Decision, ErrorState, Route

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = str(ROOT / "data" / "synthetic-dataset" / "claims.json")


def _arbiter_with_bad_outputs(monkeypatch, n_bad):
    """The first ``n_bad`` arbiter outputs cite an invented evidence id."""
    original = arbiter.decide
    calls = []

    def patched(store, claim_id, clauses, use_llm=False):
        calls.append(use_llm)
        d = original(store, claim_id, clauses, use_llm=use_llm)
        if len(calls) <= n_bad:
            d.citations = d.citations + ["ev-invented-by-the-model"]
        return d

    monkeypatch.setattr(arbiter, "decide", patched)
    return calls


# --------------------------------------------------------------------------- retry

def test_one_invalid_output_is_rejected_then_regenerated(monkeypatch):
    calls = _arbiter_with_bad_outputs(monkeypatch, n_bad=1)
    result = orchestrator.process(CLAIMS, claim_id="CLM-SYN-001")
    d = result.decision
    assert len(calls) == 2
    assert d.attempts == 2
    assert (d.decision, d.route, d.eligible_amount_eur) == (Decision.COVERED, Route.AUTOMATIC, 1550.0)
    assert "ev-invented-by-the-model" not in d.citations
    assert any(e.startswith("citation_invalid (attempt 1/3)") for e in result.errors)  # observable


def test_always_invalid_goes_to_human_review_after_max_attempts(monkeypatch):
    calls = _arbiter_with_bad_outputs(monkeypatch, n_bad=99)
    result = orchestrator.process(CLAIMS, claim_id="CLM-SYN-001")
    d = result.decision
    assert len(calls) == orchestrator.MAX_ARBITER_ATTEMPTS == d.attempts
    assert d.route == Route.HUMAN_REVIEW
    assert d.error_state == ErrorState.CITATION_INVALID
    assert "ev-invented-by-the-model" not in d.citations
    assert sum(e.startswith("citation_invalid") for e in result.errors) == 3


def test_only_the_first_attempt_may_use_the_llm(monkeypatch):
    monkeypatch.setattr(llm, "_get_client", lambda: None)
    calls = _arbiter_with_bad_outputs(monkeypatch, n_bad=99)
    orchestrator.process(CLAIMS, claim_id="CLM-SYN-001", use_llm=True)
    assert calls == [True, False, False]


def test_valid_output_needs_one_attempt():
    d = orchestrator.process(CLAIMS, claim_id="CLM-SYN-001").decision
    assert d.attempts == 1


# --------------------------------------------------------------------------- parallel agents

def test_agents_run_concurrently(monkeypatch):
    doc_run, img_run = document_agent.run, image_agent.run

    def slow(fn):
        def wrapped(claim):
            time.sleep(0.4)
            return fn(claim)
        return wrapped

    monkeypatch.setattr(document_agent, "run", slow(doc_run))
    monkeypatch.setattr(image_agent, "run", slow(img_run))
    t0 = time.perf_counter()
    result = orchestrator.process(CLAIMS, claim_id="CLM-SYN-001")
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.75, f"agents ran one after another ({elapsed:.2f}s for 2 x 0.4s)"
    assert result.agent_timings_ms["document"] >= 400 and result.agent_timings_ms["image"] >= 400
    assert (result.decision.decision, result.decision.route) == (Decision.COVERED, Route.AUTOMATIC)


def test_parallel_run_is_deterministic():
    ids = [[e.evidence_id for e in orchestrator.process(CLAIMS, claim_id="CLM-SYN-003").evidence_store.evidences]
           for _ in range(5)]
    assert all(run == ids[0] for run in ids)
    # fixed merge order: form evidence, then document, then image, then policy
    kinds = [i.split("-")[1] for i in ids[0]]
    order = {"form": 0, "attachment": 0, "doc": 1, "pdf": 1, "image": 2, "contract": 3}
    ranks = [order[k] for k in kinds if k in order]
    assert ranks == sorted(ranks)


def test_a_crashing_agent_is_recorded_and_the_claim_goes_to_review(monkeypatch):
    def boom(claim):
        raise RuntimeError("vision backend crashed")

    monkeypatch.setattr(image_agent, "run", boom)
    result = orchestrator.process(CLAIMS, claim_id="CLM-SYN-001")
    assert any(e.startswith("agent image failed: RuntimeError") for e in result.errors)
    assert result.decision.route == Route.HUMAN_REVIEW  # no image evidence: C-03
    assert "image" not in result.agent_timings_ms
