"""Contract agent: parses policy clauses and retrieves the relevant ones.

Clauses are chunked from the contract markdown (``## Clause C-XX - Title``)
and ranked by lexical overlap with the claim context. Retrieval is
deterministic so citations stay reproducible; an LLM rerank can be layered
on later without changing the interface.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..schemas import ClaimInput, Clause

_CLAUSE_RE = re.compile(r"^##\s+Clause\s+(C-\d+)\s*-\s*(.+)$", re.MULTILINE)

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "has", "have", "had", "not", "but", "all", "any", "its", "their", "they",
    "une", "des", "les", "est", "pour", "avec", "que", "qui", "dans", "sur",
    "pas", "plus", "aux", "par", "son", "sa", "ses", "une", "aux", "the",
    "a", "an", "of", "to", "in", "is", "it", "when", "between", "or", "be",
    "by", "as", "at", "on", "if", "do", "does", "did", "no", "yes", "can",
}


def parse_clauses(contract_path: str | Path) -> List[Clause]:
    """Extract numbered clauses from the synthetic policy markdown."""
    text = Path(contract_path).read_text(encoding="utf-8")
    matches = list(_CLAUSE_RE.finditer(text))
    clauses: List[Clause] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        clauses.append(Clause(
            clause_id=m.group(1),
            title=m.group(2).strip(),
            text=f"{m.group(2).strip()}. {body}",
        ))
    return clauses


def _tokens(text: str) -> set:
    words = re.findall(r"[a-zà-ÿ0-9\-]+", text.lower())
    return {w for w in words if len(w) > 2 and w not in _STOPWORDS}


def _claim_context(claim: ClaimInput) -> str:
    inc = claim.incident
    parts = [inc.type or "", inc.description or "", claim.policy.coverage or ""]
    return " ".join(p for p in parts if p)


def retrieve(clauses: List[Clause], claim: ClaimInput,
             top_k: int = 3) -> List[Clause]:
    """Rank clauses by token overlap with the claim; always keep a minimum."""
    ctx_tokens = _tokens(_claim_context(claim))
    scored: List[Tuple[float, Clause]] = []
    for c in clauses:
        clause_tokens = _tokens(c.text)
        if not clause_tokens:
            continue
        overlap_count = len(ctx_tokens & clause_tokens)
        title_overlap = len(ctx_tokens & _tokens(c.title))
        score = float(overlap_count) + 0.3 * title_overlap
        if claim.incident.type and claim.incident.type.lower() in c.text.lower():
            score += 0.5
        scored.append((score, c))
    scored.sort(key=lambda t: t[0], reverse=True)
    # Always include at least the top clause; fill up to top_k
    result = [c for _, c in scored[:top_k]]
    return result


def run(contract_path: str | Path, claim: ClaimInput) -> Tuple[List[Clause], List[str]]:
    clauses = parse_clauses(contract_path)
    if not clauses:
        return [], [f"no clauses parsed from {contract_path}"]
    return retrieve(clauses, claim), []


_DEFAULT_CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "data" / "synthetic-dataset" / "contracts" / "auto-policy-synthetic.md"
)


def default_contract_path() -> Path:
    return _DEFAULT_CONTRACT
