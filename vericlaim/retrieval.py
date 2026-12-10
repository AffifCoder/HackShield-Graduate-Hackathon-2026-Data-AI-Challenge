"""Clause retrieval (RAG): find the contract clauses that match a claim.

Three stages, the classic hybrid recipe:
  1. BM25 over the clause text: rewards rare words shared with the claim.
  2. Dense search with BAAI/bge-m3 (multilingual): matches the *meaning*, so
     "faire tracter la voiture" finds the towing clause without sharing a word.
  3. The two rankings are merged by reciprocal rank fusion (k=60, no tuning),
     then BAAI/bge-reranker-v2-m3 rereads the best candidates and orders them.

Retrieval never decides: the arbiter's rules do. It ranks clauses so that a
handler (and the coordinator's second-opinion check) can see which clause
the contract text itself points to.

Modes ($VERICLAIM_RETRIEVAL): "hybrid" (default), "bm25", "off". When the
models or sentence-transformers are missing, hybrid falls back to BM25 and
says so in `method`. Models are read from the local Hugging Face cache only:
no network call at claim time.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .schemas import Clause

DENSE_MODEL = "BAAI/bge-m3"
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
RRF_K = 60            # standard reciprocal-rank-fusion constant
RERANK_TOP = 8        # candidates reread by the reranker
BM25_K1, BM25_B = 1.5, 0.75

_STOP = set("""
a au aux avec ce ces cet cette d dans de des du elle en est et etc il ils je
j l la le les leur lui m ma mais me mes mon n ne nos notre nous on ou par pas
pour qu que qui s sa se ses si son sur ta te tes ton tu un une vos votre vous
y ete etre avait avoir ai a ont sont lorsque quand lors plus tres sans sous
the a an and or of to in is it be by as at on if for with that this from are
was were has have had not but all any its their they when between
""".split())


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def tokens(text: str) -> List[str]:
    """Lower-case, accent-free word stems (plural s/x dropped), no stop words."""
    out = []
    for w in re.findall(r"[a-z0-9]+", _fold(text)):
        if len(w) < 2 or w in _STOP:
            continue
        if len(w) > 4 and w[-1] in "sx":
            w = w[:-1]
        out.append(w)
    return out


def _clause_text(c: Clause) -> str:
    return f"{c.title}. {c.text}"


def bm25_scores(query: str, clauses: List[Clause]) -> List[float]:
    docs = [tokens(_clause_text(c)) for c in clauses]
    n = len(docs)
    if not n:
        return []
    avgdl = sum(len(d) for d in docs) / n or 1.0
    df: Counter = Counter()
    for d in docs:
        df.update(set(d))
    q = tokens(query)
    scores = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for w in q:
            if w not in tf:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            f = tf[w]
            s += idf * f * (BM25_K1 + 1) / (f + BM25_K1 * (1 - BM25_B + BM25_B * len(d) / avgdl))
        scores.append(s)
    return scores


# ---------------------------------------------------------------- models --
_lock = threading.Lock()
_dense = None
_rerank = None
_model_error: Optional[str] = None
_clause_cache: Dict[str, object] = {}


def mode() -> str:
    m = os.environ.get("VERICLAIM_RETRIEVAL", "hybrid").strip().lower()
    return m if m in ("hybrid", "bm25", "off") else "hybrid"


def _device() -> str:
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


def _load_models() -> bool:
    """Load both models from the local cache once. False if not possible."""
    global _dense, _rerank, _model_error
    if _dense is not None and _rerank is not None:
        return True
    if _model_error is not None:
        return False
    try:
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        from sentence_transformers import CrossEncoder, SentenceTransformer
        try:
            from transformers.utils import logging as hf_logging
            hf_logging.disable_progress_bar()
            hf_logging.set_verbosity_error()
        except Exception:
            pass
        dev = _device()
        _dense = SentenceTransformer(DENSE_MODEL, device=dev, local_files_only=True)
        _rerank = CrossEncoder(RERANK_MODEL, device=dev, local_files_only=True, max_length=512)
        return True
    except Exception as e:  # package or model missing, broken cache...
        _model_error = f"{type(e).__name__}: {str(e)[:160]}"
        _dense = _rerank = None
        return False


def models_available() -> bool:
    with _lock:
        return mode() == "hybrid" and _load_models()


def warm_up() -> bool:
    """Load the models (the web server calls this at startup, in the background)."""
    return models_available()


def _clause_embeddings(clauses: List[Clause]):
    key = hashlib.sha1("\n".join(f"{c.clause_id}|{_clause_text(c)}" for c in clauses).encode()).hexdigest()
    if key not in _clause_cache:
        _clause_cache[key] = _dense.encode([_clause_text(c) for c in clauses], normalize_embeddings=True,
                                           convert_to_numpy=True, show_progress_bar=False)
        if len(_clause_cache) > 8:
            _clause_cache.pop(next(iter(_clause_cache)))
    return _clause_cache[key]


# ---------------------------------------------------------------- ranking --
@dataclass
class Hit:
    clause_id: str
    title: str
    score: float                 # final score used for the order
    bm25: float
    dense: Optional[float] = None
    rerank: Optional[float] = None


@dataclass
class Retrieval:
    method: str                  # "hybrid (bm25 + bge-m3 + bge-reranker-v2-m3)", "bm25", "off"
    hits: List[Hit] = field(default_factory=list)
    ms: float = 0.0
    note: str = ""

    def rank_of(self, clause_id: str) -> Optional[int]:
        for i, h in enumerate(self.hits, 1):
            if h.clause_id == clause_id:
                return i
        return None

    def top(self, k: int) -> List[str]:
        return [h.clause_id for h in self.hits[:k]]


def rank(query: str, clauses: List[Clause], use: Optional[str] = None) -> Retrieval:
    """Rank every clause for the query. `use` overrides the environment mode."""
    t = time.perf_counter()
    m = use or mode()
    if m == "off" or not clauses:
        return Retrieval("off")
    bm = bm25_scores(query, clauses)
    order_bm = sorted(range(len(clauses)), key=lambda i: -bm[i])

    with _lock:
        ok = m == "hybrid" and _load_models()
        if not ok:
            hits = [Hit(clauses[i].clause_id, clauses[i].title, round(bm[i], 4), round(bm[i], 4))
                    for i in order_bm]
            note = "" if m == "bm25" else f"modèles indisponibles, BM25 seul ({_model_error})"
            if not any(bm):
                note = (note + " ; " if note else "") + "aucun mot en commun avec le contrat : ordre non significatif"
            return Retrieval("bm25", hits, round((time.perf_counter() - t) * 1000, 1), note)

        emb = _clause_embeddings(clauses)
        q = _dense.encode([query], normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)[0]
        dense = [float(v) for v in emb @ q]
        order_dense = sorted(range(len(clauses)), key=lambda i: -dense[i])
        # reciprocal rank fusion: robust to the two scores having different scales
        rrf = [0.0] * len(clauses)
        for order in (order_bm, order_dense):
            for r, i in enumerate(order):
                rrf[i] += 1.0 / (RRF_K + r + 1)
        fused = sorted(range(len(clauses)), key=lambda i: -rrf[i])
        cand = fused[:RERANK_TOP]
        rr = _rerank.predict([(query, _clause_text(clauses[i])) for i in cand], show_progress_bar=False)
    rr_score = {i: float(s) for i, s in zip(cand, rr)}
    final = sorted(cand, key=lambda i: -rr_score[i]) + fused[RERANK_TOP:]
    hits = []
    for i in final:
        hits.append(Hit(clauses[i].clause_id, clauses[i].title,
                        round(rr_score.get(i, rrf[i]), 4), round(bm[i], 4),
                        round(dense[i], 4), round(rr_score[i], 4) if i in rr_score else None))
    return Retrieval(f"hybrid (bm25 + {DENSE_MODEL.split('/')[1]} + {RERANK_MODEL.split('/')[1]})",
                     hits, round((time.perf_counter() - t) * 1000, 1))


INCIDENT_WORDS = {
    "collision": "collision", "accident": "accident", "mechanical_failure": "panne mécanique",
    "theft": "vol", "glass_breakage": "bris de glace", "vandalism": "vandalisme",
}


def claim_query(incident_type: Optional[str], description: Optional[str]) -> str:
    """The text searched for a claim: its declared type and the customer's words."""
    parts = [INCIDENT_WORDS.get((incident_type or "").lower(), incident_type or ""), description or ""]
    return ". ".join(p.strip() for p in parts if p and p.strip())
