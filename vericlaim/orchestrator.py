"""Deterministic orchestrator: the only place that sequences pipeline steps.

Order is fixed in code (never delegated to an LLM):
ingest -> agents -> EvidenceStore -> consistency -> fraud -> clauses ->
blind arbiter -> citation validation -> decision + letter.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

from . import arbiter, consistency as consistency_mod, fraud as fraud_mod
from .agents import (audio_agent, contract_agent, document_agent, form_agent, image_agent,
                     policy_agent)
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
MAX_ARBITER_ATTEMPTS = 3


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

    # 2. specialist agents, in parallel ----------------------------------------
    # The form, document, image and audio agents read different pieces and do not
    # depend on each other, so they run concurrently (the image agent may wait
    # on a vision model). Their outputs are merged in a FIXED order, so the
    # EvidenceStore and the decision are identical to a sequential run. An
    # agent that crashes is recorded in `errors` and the others still count.
    agent_jobs = {
        "form": lambda: (form_agent.run(claim, issues), []),
        "document": lambda: document_agent.run(claim),
        "image": lambda: image_agent.run(claim),
        "audio": lambda: audio_agent.run(claim),
    }
    timings: Dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=len(agent_jobs), thread_name_prefix="agent") as pool:
        futures = {name: pool.submit(_timed, job) for name, job in agent_jobs.items()}
    evidences = []
    for name in agent_jobs:  # fixed merge order: form, document, image, audio
        try:
            (agent_evs, agent_errors), timings[name] = futures[name].result()
        except Exception as e:  # noqa: BLE001 - one agent must not sink the claim
            errors.append(f"agent {name} failed: {type(e).__name__}: {e}")
            continue
        evidences += agent_evs
        errors += agent_errors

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
            errors=errors + [f"evidence_store: {e}"], agent_timings_ms=timings,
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
            error_state=decision.error_state, errors=errors, agent_timings_ms=timings,
        )

    # 5. contract clauses ---------------------------------------------------------
    cpath = Path(contract_path) if contract_path else DEFAULT_CONTRACT
    try:
        clauses: List[Clause] = contract_agent.parse_clauses(cpath)
    except Exception as e:
        clauses = []
        errors.append(f"contract parse failed: {e}")

    # 6-7. blind arbiter (store + clauses only, never raw pieces), then citation
    # validation. An output citing anything that does not resolve is rejected
    # and regenerated, up to MAX_ARBITER_ATTEMPTS (ARCHITECTURE.md: the
    # coordinator owns the retries). Only the first attempt may use the LLM:
    # regenerations are fully deterministic, the probabilistic part being the
    # usual source of a bad output. Every rejected attempt stays in `errors`.
    for attempt in range(1, MAX_ARBITER_ATTEMPTS + 1):
        decision = arbiter.decide(store, claim.claim_id, clauses,
                                  use_llm=use_llm and attempt == 1)
        invalid = validate_citations(decision, store, clauses)
        if not invalid:
            break
        errors.append(
            f"citation_invalid (attempt {attempt}/{MAX_ARBITER_ATTEMPTS}): {invalid}")
    decision = decision.model_copy(update={"attempts": attempt})
    if invalid:
        # Every attempt was invalid: reject explicitly, keep it observable.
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
                f"Sortie rejetee apres {attempt} tentative(s) : citations invalides "
                f"detectees ({', '.join(invalid)}). Revue humaine requise."
            ),
            attempts=attempt,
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

    return PipelineResult(
        claim=claim, evidence_store=store, decision=decision,
        error_state=decision.error_state, errors=errors, agent_timings_ms=timings,
    )


def _timed(job):
    """Run an agent job, return (its result, elapsed milliseconds)."""
    t0 = time.perf_counter()
    out = job()
    return out, round((time.perf_counter() - t0) * 1000, 2)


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
