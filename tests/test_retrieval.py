"""Clause retrieval: BM25, the hybrid models, and the fallback.

The sentences here are the developers' own, never the committed test
questions of data/contract-v2 (those are only scored by eval/run_retrieval.py).
"""
import pytest

from vericlaim import retrieval as R
from vericlaim.agents.contract_agent import parse_clauses

CONTRACT = "data/contract-v2/auto-policy-extended.md"


@pytest.fixture(scope="module")
def clauses():
    return parse_clauses(CONTRACT)


def test_tokens_fold_accents_drop_stop_words_and_plurals():
    assert R.tokens("Les Grêlons ont cabossé le capot") == ["grelon", "cabosse", "capot"]


def test_bm25_puts_the_clause_sharing_rare_words_first(clauses):
    r = R.rank("pare-brise fendu", clauses, use="bm25")
    assert r.method == "bm25" and r.top(1) == ["C-08"]
    assert len(r.hits) == len(clauses)


def test_bm25_says_when_no_word_is_shared(clauses):
    r = R.rank("zzz qqq", clauses, use="bm25")
    assert "ordre non significatif" in r.note


def test_off_mode_returns_nothing(clauses):
    assert R.rank("vol", clauses, use="off").hits == []


def test_hybrid_falls_back_to_bm25_when_models_are_missing(clauses, monkeypatch):
    monkeypatch.setattr(R, "_load_models", lambda: False)
    monkeypatch.setattr(R, "_model_error", "OSError: not in cache")
    r = R.rank("pare-brise fendu", clauses, use="hybrid")
    assert r.method == "bm25" and "BM25 seul" in r.note and r.top(1) == ["C-08"]


def test_claim_query_uses_type_and_description():
    assert R.claim_query("mechanical_failure", "Le moteur a cassé.") == "panne mécanique. Le moteur a cassé."
    assert R.claim_query("collision", "  ") == "collision"




@pytest.mark.retrieval_models
def test_hybrid_finds_the_clause_by_meaning(clauses):
    if not R.models_available():
        pytest.skip("bge models not in the local cache")
    q = "La batterie est morte et une dépanneuse a emmené la voiture."
    assert R.rank(q, clauses, use="bm25").top(1) != ["C-17"]      # no shared word
    r = R.rank(q, clauses, use="hybrid")
    assert r.method.startswith("hybrid") and r.top(1) == ["C-17"]
    assert all(h.dense is not None for h in r.hits)


# ---------------------------------------------------------------- second opinion --
from vericlaim.orchestrator import second_opinion
from vericlaim.schemas import Decision, DecisionOutput, Route


def _found(order, method="hybrid (bm25 + bge-m3 + bge-reranker-v2-m3)"):
    return R.Retrieval(method, [R.Hit(c, c, 1.0 - i / 10, 0.0) for i, c in enumerate(order)])


def _auto(citations, decision=Decision.COVERED):
    return DecisionOutput(claim_id="X", decision=decision, route=Route.AUTOMATIC, fraud_score=0.1,
                          eligible_amount_eur=900, citations=citations, confidence=0.9)


def test_second_opinion_confirms_a_clause_in_the_top_3():
    d = _auto(["C-01", "C-05", "ev-a"])
    assert second_opinion(d, _found(["C-13", "C-01", "C-14", "C-02"])) is d


def test_second_opinion_sends_an_unconfirmed_clause_to_a_handler():
    d = second_opinion(_auto(["C-01", "C-05"]), _found(["C-17", "C-18", "C-02", "C-01"]))
    assert d.route == Route.HUMAN_REVIEW and d.decision == Decision.UNDETERMINED
    assert d.eligible_amount_eur is None and "C-03" in d.citations
    assert d.review_reasons == ["clause_retrieval_mismatch:C-01:rank_4"]


def test_second_opinion_needs_the_hybrid_search_and_an_automatic_route():
    order = ["C-17", "C-18", "C-02", "C-01"]
    d = _auto(["C-01"])
    assert second_opinion(d, _found(order, method="bm25")) is d          # words only: no veto
    assert second_opinion(d, None) is d
    review = d.model_copy(update={"route": Route.HUMAN_REVIEW})
    assert second_opinion(review, _found(order)) is review                # already with a human
