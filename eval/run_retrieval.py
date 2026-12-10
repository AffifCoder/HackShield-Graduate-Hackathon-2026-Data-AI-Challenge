"""Score the clause search ONCE: BM25 alone vs BM25 + bge-m3 + reranker.

Questions:
  - data/contract-v2/retrieval-queries.json: 30 questions in the claimant's
    words, answer key committed before any run;
  - the 35 holdout claims (data/holdout-dataset, data/holdout-v2): query =
    type + description, expected clause C-01 for a collision or an accident,
    C-02 for a mechanical failure (the coverage clause of the kit contract).
Contract searched: data/contract-v2/auto-policy-extended.md (30 clauses).

Metrics per method: top-1 (expected clause first), top-1 lenient (expected or
an accepted alternative first), top-3 (expected clause in the first 3), and
MRR (mean of 1/rank of the expected clause).

Writes results/retrieval-report.md and results/retrieval-metrics.json; refuses
to overwrite them without --force.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vericlaim import retrieval as R  # noqa: E402
from vericlaim.agents.contract_agent import parse_clauses  # noqa: E402

CONTRACT = ROOT / "data" / "contract-v2" / "auto-policy-extended.md"
QUESTIONS = ROOT / "data" / "contract-v2" / "retrieval-queries.json"
HOLDOUTS = [ROOT / "data" / "holdout-dataset" / "claims.json", ROOT / "data" / "holdout-v2" / "claims.json"]
COVERAGE = {"collision": "C-01", "accident": "C-01", "mechanical_failure": "C-02"}


def load_questions():
    qs = []
    for q in json.loads(QUESTIONS.read_text(encoding="utf-8")):
        qs.append({"set": "questions", "id": q["id"], "query": q["query"],
                   "expected": q["expected"][0], "acceptable": q["acceptable"]})
    for path in HOLDOUTS:
        data = json.loads(path.read_text(encoding="utf-8"))
        for c in data["claims"] if isinstance(data, dict) else data:
            inc = c.get("incident", {})
            exp = COVERAGE.get((inc.get("type") or "").lower())
            if exp:
                qs.append({"set": "holdout", "id": c["claim_id"],
                           "query": R.claim_query(inc.get("type"), inc.get("description")),
                           "expected": exp, "acceptable": []})
    return qs


def score(rows):
    n = len(rows) or 1
    return {
        "n": len(rows),
        "top1": round(sum(r["rank"] == 1 for r in rows) / n, 3),
        "top1_lenient": round(sum(r["first"] in [r["expected"]] + r["acceptable"] for r in rows) / n, 3),
        "top3": round(sum((r["rank"] or 99) <= 3 for r in rows) / n, 3),
        "mrr": round(sum(1 / r["rank"] for r in rows if r["rank"]) / n, 3),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    report = ROOT / "results" / "retrieval-report.md"
    out_json = ROOT / "results" / "retrieval-metrics.json"
    if report.exists() and not args.force:
        raise SystemExit(f"{report} exists: the search has already been scored (use --force deliberately)")

    clauses = parse_clauses(CONTRACT)
    qs = load_questions()
    if not R.models_available():
        raise SystemExit(f"models not available ({R._model_error}): cannot compare")

    per = {"bm25": [], "hybrid": []}
    for m in per:
        for q in qs:
            r = R.rank(q["query"], clauses, use=m)
            per[m].append({**q, "rank": r.rank_of(q["expected"]), "first": r.top(1)[0],
                           "top3": r.top(3), "ms": r.ms})

    metrics = {m: {s: score([r for r in rows if r["set"] == s]) for s in ("questions", "holdout")}
               for m, rows in per.items()}
    for m, rows in per.items():
        metrics[m]["all"] = score(rows)
        warm = [r["ms"] for r in rows[1:]]
        metrics[m]["ms_median"] = sorted(warm)[len(warm) // 2] if warm else None

    out = {"date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "contract": str(CONTRACT.relative_to(ROOT)), "clauses": len(clauses),
           "models": [R.DENSE_MODEL, R.RERANK_MODEL], "metrics": metrics,
           "per_question": {m: rows for m, rows in per.items()}}
    out_json.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    def line(name, s):
        return f"| {name} | {s['n']} | {s['top1']:.0%} | {s['top1_lenient']:.0%} | {s['top3']:.0%} | {s['mrr']:.2f} |"

    L = ["# Recherche de clauses : mesure unique (BM25 seul vs BM25 + modèles)", "",
         f"- **Date (UTC)** : `{out['date_utc']}`",
         f"- **Contrat** : `{out['contract']}` ({len(clauses)} clauses, fictif)",
         f"- **Modèles** : `{R.DENSE_MODEL}` (recherche par le sens) et `{R.RERANK_MODEL}` (reclassement), "
         "fusion des classements BM25 et bge-m3 par rang réciproque (k = 60), puis reclassement des 8 premiers.",
         "- **Questions** : 30 questions écrites comme un assuré, corrigé commité avant toute exécution "
         "(`data/contract-v2/`), et les 35 dossiers holdout (clause de garantie attendue : C-01 collision/accident, C-02 panne).",
         "- **Mesuré une seule fois** : aucun réglage n'a été fait sur ces questions.", "",
         "## Résultats", "",
         "| Méthode / jeu | Questions | Top-1 | Top-1 (alternatives acceptées) | Top-3 | MRR |",
         "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for m, label in (("bm25", "BM25 seul"), ("hybrid", "BM25 + bge-m3 + reranker")):
        for s, sl in (("questions", "30 questions"), ("holdout", "35 dossiers holdout"), ("all", "total")):
            L.append(line(f"{label} · {sl}", metrics[m][s]))
    L += ["", f"Temps médian par recherche : BM25 {metrics['bm25']['ms_median']} ms, "
          f"hybride {metrics['hybrid']['ms_median']} ms (GPU RTX 4060 portable, modèles déjà chargés).", "",
          "## Détail des 30 questions", "",
          "| Question | Attendue | BM25 : 1re (rang attendue) | Hybride : 1re (rang attendue) |",
          "| --- | --- | --- | --- |"]
    hy = {r["id"]: r for r in per["hybrid"]}
    for r in per["bm25"]:
        if r["set"] != "questions":
            continue
        h = hy[r["id"]]
        mark = lambda x: "✓" if x["rank"] == 1 else ("~" if x["first"] in x["acceptable"] else "✗")
        L.append(f"| {r['id']} {r['query'][:60]} | {r['expected']} | {mark(r)} {r['first']} ({r['rank']}) | "
                 f"{mark(h)} {h['first']} ({h['rank']}) |")
    misses = [r for r in per["hybrid"] if (r["rank"] or 99) > 3]
    L += ["", "## Erreurs de la recherche hybride (clause attendue hors du top-3)", ""]
    L += [f"- `{r['id']}` « {r['query'][:90]} » : attendue {r['expected']} (rang {r['rank']}), "
          f"trouvées {', '.join(r['top3'])}" for r in misses] or ["- aucune"]
    L += ["", "## Lecture", "",
          "- La recherche **ne décide pas** : dans VeriClaim, elle sert de second avis. Une décision automatique dont la "
          "clause de garantie n'est pas dans le top-3 de la recherche hybride part chez un gestionnaire.",
          "- ✓ = clause attendue en 1re position ; ~ = une alternative acceptée en 1re position ; ✗ = autre clause en 1re position."]
    report.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:22]))


if __name__ == "__main__":
    main()
