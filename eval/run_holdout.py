#!/usr/bin/env python3
"""Evaluate the pipeline on a labelled claim set (default: the holdout set).

Measures what RESULTS_EXPECTATIONS.md asks for:
  - decision / routing accuracy, routing confusion matrix, human-review rate,
    false acceptances, ambiguous cases sent to a human;
  - fraud: confusion matrix, precision / recall / F1, score distribution,
    false-positive and false-negative examples;
  - extraction: exact match of the repair-estimate fields (amount, date, reference);
  - evidence: citations resolving to the EvidenceStore or a clause, required
    clauses cited, eligible amount;
  - operations: latency mean / p95, failures per agent, rejected outputs, cost.

Usage:
  python eval/run_holdout.py                       # holdout set -> results/holdout-*
  python eval/run_holdout.py --dataset data/synthetic-dataset --out-prefix dev-check
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vericlaim.orchestrator import process  # noqa: E402

ROUTES = ["automatic", "human_review", "fraud_review"]
HIGH_RISK = 0.60  # fraud score threshold of the "high" band
AGENTS = {  # evidence id prefix -> agent
    "ev-form-": "form", "ev-attachment-": "form",
    "ev-doc-": "document", "ev-pdf-": "document",
    "ev-image-": "image",
    "ev-contract-": "policy", "ev-policy-": "policy",
}
FAILED_STATUS = {"missing", "extraction_failed", "low_quality", "unreadable", "unsupported", "invalid"}


def agent_of(evidence_id: str) -> str:
    for prefix, agent in AGENTS.items():
        if evidence_id.startswith(prefix):
            return agent
    return "other"


def iso_date(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else s[:10]


def p95(values):
    s = sorted(values)
    return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]


def ratio(num, den):
    return round(num / den, 3) if den else None


def outcome_ok(exp, decision, route):
    allowed = [(exp["coverage_decision"], exp["route"])]
    allowed += [(a["coverage_decision"], a["route"]) for a in exp.get("acceptable_alternatives", [])]
    return (decision, route) in allowed


def run_case(dataset: Path, exp: dict) -> dict:
    cid = exp["claim_id"]
    t0 = time.perf_counter()
    result = process(str(dataset / "claims.json"), claim_id=cid,
                     policies_path=str(dataset / "policies.json"))
    latency = time.perf_counter() - t0
    d, store = result.decision, result.evidence_store
    evidences = store.evidences if store else []
    ev_ids = {e.evidence_id for e in evidences}

    decision = d.decision.value if d else None
    route = d.route.value if d else None
    citations = d.citations if d else []
    clause_ids = {c for c in citations if re.fullmatch(r"C-\d+", c)}
    unresolved = [c for c in citations if c not in ev_ids and not re.fullmatch(r"C-\d+", c)]

    # Extracted repair-estimate fields (first document evidence of each kind).
    extracted = {}
    for e in evidences:
        if agent_of(e.evidence_id) != "document":
            continue
        a = e.attributes or {}
        if "amount_eur" in a:
            extracted.setdefault("estimate_amount_eur", a["amount_eur"])
        if "document_date" in a:
            extracted.setdefault("estimate_date", iso_date(a["document_date"]))
        if "reference" in a:
            extracted.setdefault("estimate_reference", a["reference"])

    # Degraded / failed output per agent.
    agent_failures = defaultdict(list)
    for e in evidences:
        a = e.attributes or {}
        status = str(a.get("attachment_status", "")).lower()
        if status in FAILED_STATUS or re.search(r"-(unreadable|low-quality|extraction-failed)$", e.evidence_id):
            agent_failures[agent_of(e.evidence_id)].append(e.evidence_id)

    exp_fraud = exp.get("is_fraud_suspect", exp.get("fraud_risk") == "high")
    elig = d.eligible_amount_eur if d else None
    elig_ok_values = [v for v in exp.get("eligible_amount_eur_acceptable", [exp.get("eligible_amount_eur")]) if v is not None]
    return {
        "claim_id": cid,
        "scenario": exp.get("scenario"),
        "expected": {"decision": exp["coverage_decision"], "route": exp["route"],
                     "fraud_suspect": exp_fraud, "required_citations": exp.get("required_citations", []),
                     "eligible_amount_eur": exp.get("eligible_amount_eur")},
        "actual": {"decision": decision, "route": route,
                   "fraud_score": d.fraud_score if d else None,
                   "fraud_signals": d.fraud_signals if d else [],
                   "eligible_amount_eur": elig, "citations": citations,
                   "error_state": d.error_state.value if d and d.error_state else
                   (result.error_state.value if result.error_state else None),
                   "review_reasons": d.review_reasons if d else []},
        "outcome_match": outcome_ok(exp, decision, route),
        "strict_match": (decision, route) == (exp["coverage_decision"], exp["route"]),
        "decision_match": decision == exp["coverage_decision"] or outcome_ok(exp, decision, route),
        "route_match": route == exp["route"] or outcome_ok(exp, decision, route),
        "required_citations_present": all(c in clause_ids for c in exp.get("required_citations", [])),
        "unresolved_citations": unresolved,
        "eligible_amount_match": (None if exp["coverage_decision"] != "covered" or decision != "covered" or not elig_ok_values
                                  else elig is not None and any(abs(elig - v) < 0.5 for v in elig_ok_values)),
        "extraction": {k: {"expected": v, "extracted": extracted.get(k),
                           "match": (iso_date(v) == extracted.get(k)) if k == "estimate_date"
                           else (extracted.get(k) is not None and (abs(float(extracted[k]) - v) < 0.5
                                                                  if isinstance(v, (int, float)) else extracted[k] == v))}
                       for k, v in (exp.get("truth") or {}).items()},
        "agent_failures": dict(agent_failures),
        "pipeline_errors": result.errors,
        "latency_s": round(latency, 4),
    }


def aggregate(rows):
    n = len(rows)
    agg = {"n_claims": n}
    agg["outcome_accuracy"] = ratio(sum(r["outcome_match"] for r in rows), n)
    agg["strict_outcome_accuracy"] = ratio(sum(r["strict_match"] for r in rows), n)
    agg["decision_accuracy"] = ratio(sum(r["decision_match"] for r in rows), n)
    agg["route_accuracy"] = ratio(sum(r["route_match"] for r in rows), n)
    agg["human_review_rate"] = ratio(sum(r["actual"]["route"] in ("human_review", "fraud_review") for r in rows), n)

    conf = {e: {a: 0 for a in ROUTES + ["none"]} for e in ROUTES}
    for r in rows:
        conf[r["expected"]["route"]][r["actual"]["route"] or "none"] += 1
    agg["routing_confusion_expected_x_actual"] = conf

    ambiguous = [r for r in rows if r["expected"]["route"] != "automatic"]
    agg["ambiguous_sent_to_human"] = f"{sum(r['actual']['route'] in ('human_review', 'fraud_review') for r in ambiguous)}/{len(ambiguous)}"
    false_acc = [r["claim_id"] for r in rows if r["actual"]["decision"] == "covered" and r["actual"]["route"] == "automatic"
                 and not r["outcome_match"]]
    agg["false_acceptances"] = {"count": len(false_acc), "of": sum(r["expected"]["decision"] != "covered" for r in rows), "claims": false_acc}

    # Fraud: positive = suspected fraud. Predicted by route (fraud_review) and by score band.
    for name, pred in (("by_route", lambda r: r["actual"]["route"] == "fraud_review"),
                       ("by_score_high_band", lambda r: (r["actual"]["fraud_score"] or 0) >= HIGH_RISK)):
        tp = sum(r["expected"]["fraud_suspect"] and pred(r) for r in rows)
        fp = sum((not r["expected"]["fraud_suspect"]) and pred(r) for r in rows)
        fn = sum(r["expected"]["fraud_suspect"] and not pred(r) for r in rows)
        tn = n - tp - fp - fn
        prec, rec = ratio(tp, tp + fp), ratio(tp, tp + fn)
        f1 = round(2 * prec * rec / (prec + rec), 3) if prec and rec else 0.0
        agg[f"fraud_{name}"] = {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": prec, "recall": rec, "f1": f1,
                                "false_positives": [r["claim_id"] for r in rows if not r["expected"]["fraud_suspect"] and pred(r)],
                                "false_negatives": [r["claim_id"] for r in rows if r["expected"]["fraud_suspect"] and not pred(r)]}
    agg["fraud_score_distribution"] = {
        "suspects": sorted(round(r["actual"]["fraud_score"] or 0, 2) for r in rows if r["expected"]["fraud_suspect"]),
        "non_suspects": sorted(round(r["actual"]["fraud_score"] or 0, 2) for r in rows if not r["expected"]["fraud_suspect"]),
        "review_threshold": 0.30, "high_threshold": HIGH_RISK}

    fields = [(k, v["match"]) for r in rows for k, v in r["extraction"].items()]
    per_field = defaultdict(lambda: [0, 0])
    for k, ok in fields:
        per_field[k][0] += ok
        per_field[k][1] += 1
    agg["extraction_exact_match"] = {"overall": f"{sum(ok for _, ok in fields)}/{len(fields)}",
                                     "rate": ratio(sum(ok for _, ok in fields), len(fields)),
                                     "per_field": {k: f"{a}/{b}" for k, (a, b) in per_field.items()}}

    n_cit = sum(len(r["actual"]["citations"]) for r in rows)
    n_bad = sum(len(r["unresolved_citations"]) for r in rows)
    agg["citations"] = {"total": n_cit, "unresolved": n_bad, "valid_rate": ratio(n_cit - n_bad, n_cit),
                        "required_clauses_present_rate": ratio(sum(r["required_citations_present"] for r in rows), n),
                        "decisions_without_citation": sum(not r["actual"]["citations"] for r in rows)}
    em = [r["eligible_amount_match"] for r in rows if r["eligible_amount_match"] is not None]
    agg["eligible_amount_accuracy"] = f"{sum(em)}/{len(em)}"

    fail = Counter()
    for r in rows:
        for agent in r["agent_failures"]:
            fail[agent] += 1
    agg["failures_per_agent"] = {a: f"{fail[a]}/{n}" for a in ("form", "document", "image", "policy")}
    agg["rejected_outputs"] = {
        "citation_invalid": sum(any(e.startswith("citation_invalid") for e in r["pipeline_errors"]) for r in rows),
        "store_validation": sum(any(e.startswith("store:") for e in r["pipeline_errors"]) for r in rows)}
    lat = [r["latency_s"] for r in rows]
    agg["latency_s"] = {"mean": round(statistics.mean(lat), 4), "p95": round(p95(lat), 4)}
    agg["cost_per_claim_usd"] = 0.0
    return agg


def markdown(agg, rows, dataset):
    L = [f"# Evaluation on `{dataset}`", "",
         f"{agg['n_claims']} claims, deterministic mode (no LLM), cost 0 USD per claim.", "",
         "| Metric | Value |", "| --- | --- |",
         f"| Correct outcome (decision + route) | {agg['outcome_accuracy']:.1%} (strict, without accepted alternatives: {agg['strict_outcome_accuracy']:.1%}) |",
         f"| Decision accuracy | {agg['decision_accuracy']:.1%} |",
         f"| Routing accuracy | {agg['route_accuracy']:.1%} |",
         f"| Human / fraud review rate | {agg['human_review_rate']:.1%} |",
         f"| Ambiguous cases sent to a human | {agg['ambiguous_sent_to_human']} |",
         f"| False acceptances | {agg['false_acceptances']['count']} / {agg['false_acceptances']['of']} |",
         f"| Fraud (route) precision / recall / F1 | {agg['fraud_by_route']['precision']} / {agg['fraud_by_route']['recall']} / {agg['fraud_by_route']['f1']} |",
         f"| Extraction exact match | {agg['extraction_exact_match']['overall']} |",
         f"| Valid citations | {agg['citations']['valid_rate']} ({agg['citations']['unresolved']} unresolved / {agg['citations']['total']}) |",
         f"| Required clauses cited | {agg['citations']['required_clauses_present_rate']:.1%} |",
         f"| Eligible amount correct | {agg['eligible_amount_accuracy']} |",
         f"| Latency mean / p95 | {agg['latency_s']['mean']*1000:.1f} ms / {agg['latency_s']['p95']*1000:.1f} ms |", "",
         "## Routing (rows: expected, columns: actual)", "",
         "| expected \\ actual | " + " | ".join(ROUTES + ["none"]) + " |", "| --- |" + " ---: |" * (len(ROUTES) + 1)]
    for e, cols in agg["routing_confusion_expected_x_actual"].items():
        L.append(f"| {e} | " + " | ".join(str(cols[a]) for a in ROUTES + ["none"]) + " |")
    fr = agg["fraud_by_route"]
    L += ["", "## Fraud (positive = suspected fraud, predicted = routed to fraud review)", "",
          "| | predicted fraud | predicted not fraud |", "| --- | ---: | ---: |",
          f"| suspected fraud | {fr['tp']} | {fr['fn']} |", f"| not suspected | {fr['fp']} | {fr['tn']} |", "",
          f"False positives: {', '.join(fr['false_positives']) or 'none'}. False negatives: {', '.join(fr['false_negatives']) or 'none'}.", "",
          f"Score distribution: suspects {agg['fraud_score_distribution']['suspects']}; others {agg['fraud_score_distribution']['non_suspects']}.", "",
          "## Failures per agent (claims with a degraded or failed output)", ""]
    L += [f"- {a}: {v}" for a, v in agg["failures_per_agent"].items()]
    L += ["", "## Per claim", "", "| Claim | Scenario | Expected | Actual | Fraud score | OK |", "| --- | --- | --- | --- | ---: | :---: |"]
    for r in rows:
        e, a = r["expected"], r["actual"]
        L.append(f"| {r['claim_id']} | {r['scenario']} | {e['decision']} / {e['route']} | {a['decision']} / {a['route']} | "
                 f"{(a['fraud_score'] or 0):.2f} | {'yes' if r['outcome_match'] else '**no**'} |")
    wrong = [r for r in rows if not r["outcome_match"]]
    if wrong:
        L += ["", "## Errors", ""]
        for r in wrong:
            a = r["actual"]
            L.append(f"- **{r['claim_id']}** ({r['scenario']}): expected {r['expected']['decision']} / {r['expected']['route']}, "
                     f"got {a['decision']} / {a['route']}. Signals: {'; '.join(a['fraud_signals']) or 'none'}. "
                     f"Review reasons: {', '.join(a['review_reasons']) or 'none'}.")
    return "\n".join(L) + "\n"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", default=str(ROOT / "data" / "holdout-dataset"))
    p.add_argument("--out-prefix", default="holdout")
    args = p.parse_args()
    dataset = Path(args.dataset)
    expected = json.loads((dataset / "expected-results.json").read_text(encoding="utf-8"))

    rows = [run_case(dataset, exp) for exp in expected]
    agg = aggregate(rows)
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    rel = dataset.resolve().relative_to(ROOT).as_posix() if dataset.resolve().is_relative_to(ROOT) else str(dataset)
    (out / f"{args.out_prefix}-metrics.json").write_text(
        json.dumps({"dataset": rel, "aggregate": agg, "cases": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / f"{args.out_prefix}-report.md").write_text(markdown(agg, rows, rel), encoding="utf-8")

    print(f"{rel}: outcome {agg['outcome_accuracy']:.1%} | routing {agg['route_accuracy']:.1%} | "
          f"fraud P/R {agg['fraud_by_route']['precision']}/{agg['fraud_by_route']['recall']} | "
          f"extraction {agg['extraction_exact_match']['overall']} | citations valid {agg['citations']['valid_rate']}")
    for r in rows:
        if not r["outcome_match"]:
            print(f"  WRONG {r['claim_id']}: expected {r['expected']['decision']}/{r['expected']['route']} "
                  f"got {r['actual']['decision']}/{r['actual']['route']}")
    print(f"-> results/{args.out_prefix}-report.md, results/{args.out_prefix}-metrics.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
