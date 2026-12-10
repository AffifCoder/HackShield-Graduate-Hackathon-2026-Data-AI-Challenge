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
