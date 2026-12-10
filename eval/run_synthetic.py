#!/usr/bin/env python3
"""Run the 4 synthetic cases + demo claim, compare with expected-results.json,
and write results/synthetic-metrics.json."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vericlaim.orchestrator import process  # noqa: E402

CLAIMS = ROOT / "data" / "synthetic-dataset" / "claims.json"
EXPECTED = ROOT / "data" / "synthetic-dataset" / "expected-results.json"
RESULTS = ROOT / "results"

BAND_ORDER = {"low": 0, "unknown": 1, "review": 1, "high": 2}


def band_of(score: float) -> str:
    if score < 0.30:
        return "low"
    if score < 0.60:
        return "review"
    return "high"


def band_match(expected: str, actual_score: float) -> bool:
    actual = band_of(actual_score)
    if expected == "unknown":
        return actual in ("low", "review")
    if expected == "high":
        return actual == "high"
    return actual == expected


def main() -> int:
    expected = {e["claim_id"]: e for e in json.loads(EXPECTED.read_text())}
    rows = []
    latencies = []
    by_id = {}

    for cid in ["CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"]:
        t0 = time.perf_counter()
        result = process(str(CLAIMS), claim_id=cid)
        latency = time.perf_counter() - t0
        latencies.append(latency)
        by_id[cid] = result
        d = result.decision
        exp = expected[cid]
        row = {
            "claim_id": cid,
            "expected": exp,
            "actual": {
                "decision": d.decision.value if d else None,
                "route": d.route.value if d else None,
                "fraud_score": d.fraud_score if d else None,
                "fraud_band": band_of(d.fraud_score) if d else None,
                "citations": d.citations if d else [],
                "eligible_amount_eur": d.eligible_amount_eur if d else None,
                "error_state": d.error_state.value if d and d.error_state else None,
            },
            "latency_s": round(latency, 3),
            "decision_match": bool(d and d.decision.value == exp["coverage_decision"]),
            "route_match": bool(d and d.route.value == exp["route"]),
            "fraud_band_match": bool(d and band_match(exp["fraud_risk"], d.fraud_score)),
            "required_citations_present": bool(d and all(
                c in d.citations for c in exp["required_citations"]
            )),
        }
        rows.append(row)
        # persist per-case artifacts for the demo
        out_dir = RESULTS / cid
        from vericlaim.orchestrator import write_outputs
        write_outputs(result, out_dir)

    # demo claim
    t0 = time.perf_counter()
    demo = process(str(ROOT / "data" / "sample-claim"))
    demo_latency = time.perf_counter() - t0

    n = len(rows)
    metrics = {
        "cases": rows,
        "demo_claim": {
            "claim_id": demo.claim.claim_id if demo.claim else None,
            "decision": demo.decision.decision.value if demo.decision else None,
            "route": demo.decision.route.value if demo.decision else None,
            "fraud_score": demo.decision.fraud_score if demo.decision else None,
            "eligible_amount_eur": demo.decision.eligible_amount_eur if demo.decision else None,
            "latency_s": round(demo_latency, 3),
        },
        "aggregate": {
            "decision_accuracy": round(sum(r["decision_match"] for r in rows) / n, 3),
            "route_accuracy": round(sum(r["route_match"] for r in rows) / n, 3),
            "fraud_band_accuracy": round(sum(r["fraud_band_match"] for r in rows) / n, 3),
            "required_citations_rate": round(
                sum(r["required_citations_present"] for r in rows) / n, 3),
            "human_review_rate": round(
                sum(1 for r in rows if r["actual"]["route"] in ("human_review", "fraud_review")) / n, 3),
            "mean_latency_s": round(sum(latencies) / n, 3),
            "p95_latency_s": round(sorted(latencies)[-1], 3),
        },
    }

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "synthetic-metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False))

    # example decision file required by RESULTS_EXPECTATIONS.md: like the
    # kit's example, the covered CLM-SYN-001 (1850 EUR - 300 EUR deductible)
    example = by_id["CLM-SYN-001"].decision
    if example is not None:
        (RESULTS / "example-decision.json").write_text(
            json.dumps(example.model_dump(mode="json"), indent=2,
                       ensure_ascii=False))

    print(json.dumps(metrics["aggregate"], indent=2))
    for r in rows:
        flag = "OK " if (r["decision_match"] and r["route_match"]) else "DIFF"
        print(f"{flag} {r['claim_id']}: exp={r['expected']['coverage_decision']}/{r['expected']['route']} "
              f"got={r['actual']['decision']}/{r['actual']['route']} fraud={r['actual']['fraud_score']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
