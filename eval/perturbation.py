#!/usr/bin/env python3
"""Perturbation tests: missing attachment, corrupted document, contradictory dates.

Builds temporary claim variants and verifies the pipeline degrades
gracefully (review states, never silent wrong answers).
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vericlaim.orchestrator import process  # noqa: E402

SAMPLE = ROOT / "data" / "sample-claim"


def make_variant(tmp: Path, mutate) -> Path:
    """Copy sample-claim into tmp and apply mutate(claim_dict)."""
    dst = tmp / "claim"
    dst.mkdir(parents=True, exist_ok=True)
    claim = json.loads((SAMPLE / "claim.json").read_text())
    mutate(claim)
    (dst / "claim.json").write_text(json.dumps(claim, indent=2))
    for att in claim.get("attachments", []):
        src = SAMPLE / att["path"]
        if src.exists():
            shutil.copy(src, dst / att["path"])
    return dst


def run_case(name: str, mutate) -> dict:
    with tempfile.TemporaryDirectory() as td:
        src = make_variant(Path(td), mutate)
        result = process(str(src))
        d = result.decision
        return {
            "case": name,
            "decision": d.decision.value if d else None,
            "route": d.route.value if d else None,
            "error_state": d.error_state.value if d and d.error_state else None,
            "needs_human_review": d.needs_human_review if d else None,
            "explanation": d.explanation[:160] if d else None,
            "pipeline_errors": result.errors,
        }


def main() -> int:
    cases = []

    # P1: remove the repair estimate -> missing evidence -> human review
    def p1(claim):
        claim["attachments"] = [
            a for a in claim["attachments"] if "estimate" not in a["path"]
        ]
    cases.append(run_case("missing_repair_estimate", p1))

    # P2: corrupted estimate file (unreadable content replaced by binary junk)
    def p2(claim):
        pass  # files copied as-is; corruption applied after copy below
    with tempfile.TemporaryDirectory() as td:
        src = make_variant(Path(td), p2)
        (src / "repair-estimate.txt").write_bytes(b"\x00\x01\x02\xff" * 100)
        result = process(str(src))
        d = result.decision
        cases.append({
            "case": "corrupted_estimate",
            "decision": d.decision.value if d else None,
            "route": d.route.value if d else None,
            "error_state": d.error_state.value if d and d.error_state else None,
            "needs_human_review": d.needs_human_review if d else None,
            "explanation": d.explanation[:160] if d else None,
            "pipeline_errors": result.errors,
        })

    # P3: contradictory dates - incident after declaration
    def p3(claim):
        claim["incident"]["date"] = "2026-12-01"  # after declared_at 2026-11-18
    cases.append(run_case("incident_after_declaration", p3))

    # P4: unsupported attachment type
    def p4(claim):
        claim["attachments"].append({"type": "image", "path": "fake.xyz"})
    cases.append(run_case("unsupported_attachment", p4))

    out = {"perturbations": cases}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "perturbation-results.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
