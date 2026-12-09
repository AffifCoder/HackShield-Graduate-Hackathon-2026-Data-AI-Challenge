"""Deterministic orchestrator: the only place that sequences pipeline steps.

Order is fixed in code (never delegated to an LLM):
ingest -> agents -> EvidenceStore -> consistency -> fraud -> clauses ->
blind arbiter -> citation validation -> decision + letter.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from . import arbiter, consistency as consistency_mod, fraud as fraud_mod
from .agents import contract_agent, document_agent, form_agent, image_agent, policy_agent
from .evidence_store import (
    EvidenceStoreBuilder, store_to_dict, validate_citations, validate_store,
)
from .ingest import IngestError, load_claim_bundle
from .letter import render_letter
from .schemas import (
    Clause, Decision, DecisionOutput, ErrorState, PipelineResult, Route,
)

DEFAULT_POLICIES = (
    Path(__file__).resolve().parents[1]
    / "data" / "synthetic-dataset" / "policies.json"
)
DEFAULT_CONTRACT = contract_agent.default_contract_path()


def process(
    source: str,
    claim_id: Optional[str] = None,
    policies_path: Optional[str] = None,
    contract_path: Optional[str] = None,
    use_llm: bool = False,
) -> PipelineResult:
    """Run the full pipeline on a claim folder or claims.json entry."""
    # 1. ingest + attachment validation -------------------------------------
    try:
        loaded = load_claim_bundle(source, claim_id)
    except IngestError as e:
        return _failed_result(source, claim_id, e)

    claim = loaded.claim
    issues = loaded.issues
    errors: List[str] = []

    blocking = [i for i in issues if i.status in ("missing", "unreadable")]
    if claim.attachments and len(blocking) == len(claim.attachments):
        return PipelineResult(
            claim=claim, error_state=ErrorState.INVALID_INPUT,
            errors=[f"all attachments unusable: {i.path} ({i.detail})" for i in blocking],
        )

    # 2. specialist agents ----------------------------------------------------
    evidences = []
    evidences += form_agent.run(claim, issues)
    doc_evs, doc_errors = document_agent.run(claim)
    evidences += doc_evs
    errors += doc_errors
    img_evs, img_errors = image_agent.run(claim)
    evidences += img_evs
    errors += img_errors

    # policy record -> contract evidence
    policy = None
    policies_file = Path(policies_path) if policies_path else DEFAULT_POLICIES
    if policies_file.exists():
        try:
            policies = policy_agent.load_policies(policies_file)
            policy = policies.get(claim.policy.policy_id or "")
        except Exception as e:
            errors.append(f"policies load failed: {e}")
    evidences += policy_agent.run(policy, claim)

    # 3. EvidenceStore ---------------------------------------------------------
    builder = EvidenceStoreBuilder(claim.claim_id, claim.domain)
    try:
        builder.add_many(evidences)
    except Exception as e:
        return PipelineResult(
            claim=claim, error_state=ErrorState.EXTRACTION_FAILED,
            errors=errors + [f"evidence_store: {e}"],
        )
    store = builder.build()

    # 4. consistency + fraud -----------------------------------------------------
    report = consistency_mod.check(claim, store.evidences, policy, issues)
    store.consistency = report
    store.fraud = fraud_mod.score(claim, store.evidences, report, issues)
    problems = validate_store(store)
    if problems:
        # ARCHITECTURE.md: the arbiter receives ONLY validated store content.
        # An invalid store never reaches it; the dossier goes to review.
        errors += [f"store: {p}" for p in problems]
        decision = DecisionOutput(
            claim_id=claim.claim_id,
            decision=Decision.UNDETERMINED,
            route=Route.HUMAN_REVIEW,
            fraud_score=store.fraud.score,
            fraud_signals=store.fraud.signals,
            fraud_details=store.fraud.details,
            citations=[],
            confidence=0.0,
            needs_human_review=True,
            explanation=(
                "EvidenceStore invalide : l'arbitre n'a pas ete appele. "
                "Revue humaine requise."
            ),
            error_state=ErrorState.EXTRACTION_FAILED,
            review_reasons=[f"store_validation:{p}" for p in problems],
        )
        return PipelineResult(
            claim=claim, evidence_store=store, decision=decision,
            error_state=decision.error_state, errors=errors,
        )

    # 5. contract clauses ---------------------------------------------------------
    cpath = Path(contract_path) if contract_path else DEFAULT_CONTRACT
    try:
        clauses: List[Clause] = contract_agent.parse_clauses(cpath)
    except Exception as e:
        clauses = []
        errors.append(f"contract parse failed: {e}")

    # 6. blind arbiter (store + clauses only, never raw pieces)
    decision = arbiter.decide(store, claim.claim_id, clauses, use_llm=use_llm)

    # 7. citation validation ---------------------------------------------------------
    invalid = validate_citations(decision, store, clauses)
    if invalid:
        # Reject the invalid output explicitly; keep it observable.
        decision = DecisionOutput(
            claim_id=claim.claim_id,
            decision=decision.decision,
            route=Route.HUMAN_REVIEW,
            fraud_score=decision.fraud_score,
            fraud_signals=decision.fraud_signals,
            fraud_details=decision.fraud_details,
            eligible_amount_eur=decision.eligible_amount_eur,
            citations=[c for c in decision.citations if c not in invalid],
            confidence=0.0,
            needs_human_review=True,
            explanation=(
                "Sortie rejetee: citations invalides detectees "
                f"({', '.join(invalid)}). Revue humaine requise."
            ),
            # keep a more specific upstream state (e.g. extraction_failed
            # on an empty store); otherwise flag the citation failure
            error_state=(
                decision.error_state
                if decision.error_state not in (None, ErrorState.NEEDS_HUMAN_REVIEW)
                else ErrorState.CITATION_INVALID
            ),
            review_reasons=list(decision.review_reasons)
            + [f"invalid_citations:{','.join(invalid)}"],
        )
        errors.append(f"citation_invalid: {invalid}")

    return PipelineResult(
        claim=claim, evidence_store=store, decision=decision,
        error_state=decision.error_state, errors=errors,
    )


def _failed_result(source: str, claim_id: Optional[str], e: IngestError) -> PipelineResult:
    """Build a minimal result when the claim cannot even be loaded."""
    from .schemas import ClaimInput

    claim = ClaimInput(claim_id=claim_id or "unknown")
    return PipelineResult(
        claim=claim, error_state=e.error_state, errors=[e.message],
    )


def write_outputs(result: PipelineResult, out_dir: str | Path) -> dict:
    """Persist evidence-store.json, decision.json and letter.txt."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    if result.evidence_store is not None:
        p = out / "evidence-store.json"
        p.write_text(
            __import__("json").dumps(store_to_dict(result.evidence_store), indent=2,
                                     ensure_ascii=False),
            encoding="utf-8",
        )
        written["evidence_store"] = str(p)
    if result.decision is not None:
        p = out / "decision.json"
        p.write_text(
            __import__("json").dumps(result.decision.model_dump(mode="json"),
                                     indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        written["decision"] = str(p)
        lp = out / "letter.txt"
        lp.write_text(render_letter(result.decision), encoding="utf-8")
        written["letter"] = str(lp)
    if result.error_state is not None and result.decision is None:
        p = out / "error.json"
        p.write_text(
            __import__("json").dumps(
                {"error_state": result.error_state.value, "errors": result.errors},
                indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        written["error"] = str(p)
    return written
