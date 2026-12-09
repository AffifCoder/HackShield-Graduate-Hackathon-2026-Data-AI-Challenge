"""Policy agent: turns the policy record into contract-type evidence.

Coverage, deductible and effective window become citable evidence so the
arbiter never needs the raw policy file - it only reads the EvidenceStore.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..schemas import ClaimInput, Evidence


def load_policies(path: str | Path) -> Dict[str, Dict[str, Any]]:
    import json

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("policies", list(data.values()))
    return {str(p["policy_id"]): p for p in data if p.get("policy_id")}


def run(policy: Optional[Dict[str, Any]], claim: ClaimInput) -> List[Evidence]:
    if not policy:
        return []
    pid = policy.get("policy_id") or claim.policy.policy_id or "unknown"
    evidences: List[Evidence] = []

    coverages = policy.get("coverage") or []
    if coverages:
        evidences.append(Evidence(
            evidence_id="ev-contract-coverages",
            source_type="contract",
            source_ref=f"policies.json#{pid}#coverage",
            claim=f"La police {pid} couvre : {', '.join(map(str, coverages))}.",
            confidence=0.95,
            attributes={"coverages": coverages, "policy_id": pid},
        ))
    if policy.get("deductible_eur") is not None:
        evidences.append(Evidence(
            evidence_id="ev-contract-deductible",
            source_type="contract",
            source_ref=f"policies.json#{pid}#deductible",
            claim=f"La franchise de la police {pid} est de {policy['deductible_eur']:g} EUR.",
            confidence=0.95,
            attributes={"deductible_eur": policy["deductible_eur"], "policy_id": pid},
        ))
    if policy.get("effective_from") or policy.get("effective_to"):
        evidences.append(Evidence(
            evidence_id="ev-contract-effective-window",
            source_type="contract",
            source_ref=f"policies.json#{pid}#effective",
            claim=(
                f"La police {pid} est valable du {policy.get('effective_from')} "
                f"au {policy.get('effective_to')}."
            ),
            confidence=0.95,
            attributes={
                "effective_from": policy.get("effective_from"),
                "effective_to": policy.get("effective_to"),
                "policy_id": pid,
            },
        ))
    return evidences
