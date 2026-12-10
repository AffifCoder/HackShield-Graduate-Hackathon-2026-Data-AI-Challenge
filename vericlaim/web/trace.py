"""Turn one pipeline run into the steps the web page shows.

Nothing here decides anything: the claim goes through the normal
``orchestrator.process`` and this module only lays out what each step saw and
produced, so a viewer can follow the claim from the files to the decision.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import fraud as fraud_mod
from ..agents import audio_agent, contract_agent
from ..ingest import load_claim_bundle, resolve_attachment_path
from ..letter import render_letter
from ..orchestrator import DEFAULT_CONTRACT, SECOND_OPINION_TOP, process

# The demo uses the 30-clause contract, so the clause search has a real
# contract to search. Its C-01..C-05 keep the kit's meaning.
EXTENDED_CONTRACT = Path(__file__).resolve().parents[2] / "data" / "contract-v2" / "auto-policy-extended.md"
from ..schemas import Evidence, PipelineResult

IMAGE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
TEXT_EXTS = {".txt", ".md"}
TRANSCRIPT_EXTS = {".vtt", ".srt"}
SOUND_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac"}

AGENTS = [
    ("form", "Formulaire", "Lit les champs déclarés par l'assuré."),
    ("document", "Devis", "Extrait montant, date, zone et référence du devis."),
    ("image", "Photos", "Repère le dommage, sa zone et sa gravité."),
    ("audio", "Appel", "Lit la transcription : ce que l'assuré dit au téléphone."),
    ("policy", "Police", "Charge garanties, franchise et période de validité."),
]

_ISSUES = [
    (r"incident_date_after_declaration", "dates", "La date de l'incident est postérieure à la déclaration."),
    (r"late_declaration_(\d+)d", "dates", "Déclaration tardive ({0} jours après l'incident)."),
    (r"document_predates_incident", "dates", "Un document est daté d'avant l'incident."),
    (r"amount_mismatch_form_([\d.]+)_doc_([\d.]+)", "amounts",
     "Montant déclaré ({0} EUR) différent du devis ({1} EUR)."),
    (r"damage_observed_but_mechanical_failure_declared", "type",
     "Des dommages sont visibles alors qu'une panne mécanique est déclarée."),
    (r"zone_contradiction", "zone", "La zone déclarée ne correspond pas à celle du devis ou des photos."),
    (r"audio_zone_contradiction", "call", "La zone citée au téléphone contredit l'écrit, le devis ou les photos."),
    (r"audio_date_contradiction", "call", "La date citée au téléphone diffère de la date de l'incident."),
    (r"attachment_problems:(\d+)", "files", "{0} pièce(s) manquante(s) ou inexploitable(s)."),
    (r"images_not_analyzed", "files", "Les photos n'ont pas pu être analysées."),
    (r"incident_before_policy_start", "policy", "L'incident est antérieur au début de la police."),
    (r"incident_after_policy_end", "policy", "L'incident est postérieur à la fin de la police."),
]
CHECKS = [
    ("dates", "Dates (incident, déclaration, devis)"),
    ("amounts", "Montant déclaré et devis"),
    ("zone", "Zone déclarée, devis et photos"),
    ("call", "Appel et dossier écrit"),
    ("type", "Type de sinistre et dommages vus"),
    ("policy", "Période de validité de la police"),
    ("files", "Pièces jointes présentes et lisibles"),
]
ROUTES = {
    "automatic": "Décision automatique",
    "human_review": "Revue humaine",
    "fraud_review": "Revue fraude",
}
DECISIONS = {"covered": "Couvert", "not_covered": "Non couvert", "undetermined": "Indéterminé"}
BANDS = {"low": "faible", "review": "à examiner", "high": "élevé"}


def agent_of(e: Evidence) -> str:
    if e.evidence_id.startswith(("ev-form-", "ev-attachment-")):
        return "form"
    return {"pdf": "document", "image": "image", "audio": "audio",
            "contract": "policy"}.get(e.source_type.value, "form")


def _issue(issue: str) -> Dict[str, str]:
    for pattern, check, text in _ISSUES:
        m = re.fullmatch(pattern, issue)
        if m:
            return {"code": issue, "check": check, "text": text.format(*m.groups())}
    return {"code": issue, "check": "other", "text": issue}


def _preview(path: Path, kind: str, url: str) -> Dict[str, Any]:
    ext = path.suffix.lower()
    if not path.exists():
        return {"kind": "missing"}
    if ext in IMAGE_EXTS:
        return {"kind": "image", "url": url}
    if ext in SOUND_EXTS:
        return {"kind": "sound", "url": url}
    try:
        raw = path.read_bytes()[:200_000]
    except Exception:
        return {"kind": "unreadable"}
    if b"\x00" in raw[:4096]:
        return {"kind": "binary"}
    text = raw.decode("utf-8", errors="replace")
    if ext in TRANSCRIPT_EXTS or kind == "audio":
        lines = audio_agent.parse_transcript(text)
        roles = [audio_agent._role(s) for s, _ in lines]
        has_caller = "caller" in roles
        return {"kind": "transcript", "lines": [
            {"speaker": s, "role": r, "text": t[:300],
             "used": (r == "caller") if has_caller else (r != "agent")}
            for (s, t), r in zip(lines[:40], roles[:40])]}
    sample = text[:2000]
    if sample and sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\t\r") / len(sample) > 0.3:
        return {"kind": "binary"}
    return {"kind": "text", "text": "\n".join(text.splitlines()[:30])[:3000]}


def run_claim(source: str, claim_id: Optional[str], policies_path: Optional[str],
              run_id: str, contract_path: Optional[str] = None) -> Dict[str, Any]:
    """Process a claim and return (trace, list of attachment paths served)."""
    contract = contract_path or (str(EXTENDED_CONTRACT) if EXTENDED_CONTRACT.exists() else None)
    result: PipelineResult = process(source, claim_id=claim_id, policies_path=policies_path,
                                     contract_path=contract)
    try:
        loaded = load_claim_bundle(source, claim_id)
        status = {i.path: (i.status, i.detail) for i in loaded.issues}
    except Exception:
        status = {}
    return build_trace(result, status, run_id)


def build_trace(result: PipelineResult, status: Dict[str, Any], run_id: str) -> Dict[str, Any]:
    claim = result.claim
    store = result.evidence_store
    evidences = store.evidences if store else []
    d = result.decision

    # 1. the claim as filed ----------------------------------------------------
    # a file can exist and still be unusable: the agents say so in the store
    agent_status = {e.attributes.get("path"): e.attributes["attachment_status"]
                    for e in evidences if e.attributes.get("attachment_status")}
    files: List[Dict[str, Any]] = []
    paths: List[str] = []
    for i, att in enumerate(claim.attachments):
        path = resolve_attachment_path(claim, att)
        st, detail = status.get(att.path, ("ok" if path.exists() else "missing", ""))
        if st == "ok" and att.path in agent_status:
            st = agent_status[att.path]
        preview = _preview(path, att.type, f"/api/runs/{run_id}/files/{i}")
        yolo = next((e for e in evidences if e.source_ref == f"{path.name}#yolo"), None)
        if yolo is not None and preview.get("kind") == "image":
            # the local damage model looked at this photo: offer the drawn outlines
            preview["annotated"] = f"/api/runs/{run_id}/files/{i}/annotated"
            preview["detections"] = yolo.attributes.get("detections", [])
            preview["severity"] = yolo.attributes.get("severity")
        files.append({"index": i, "name": Path(att.path).name, "type": att.type,
                      "status": st, "detail": detail, "preview": preview})
        paths.append(str(path))
    inc = claim.incident
    ingest = {
        "form": {
            "Dossier": claim.claim_id, "Police": claim.policy.policy_id,
            "Date de l'incident": inc.date, "Type": inc.type,
            "Description": inc.description, "Déclaré le": claim.declared_at,
            "Montant déclaré (EUR)": inc.estimated_amount_eur,
        },
        "files": files,
        "status": "error" if result.decision is None else (
            "warn" if any(f["status"] != "ok" for f in files) else "ok"),
    }

    # 2. agents ------------------------------------------------------------------
    by_agent: Dict[str, List[Dict[str, Any]]] = {k: [] for k, _, _ in AGENTS}
    ev_list = []
    for e in evidences:
        item = {"id": e.evidence_id, "source": e.source_type.value, "agent": agent_of(e),
                "claim": e.claim, "confidence": e.confidence,
                "attributes": e.attributes, "source_ref": e.source_ref}
        ev_list.append(item)
        by_agent[item["agent"]].append(item)
    agent_files = {"form": [], "document": [], "image": [], "audio": [], "policy": []}
    for f in files:
        key = {"pdf": "document", "document": "document", "image": "image",
               "audio": "audio"}.get(f["type"])
        if key:
            agent_files[key].append(f["index"])
    agents = [{"key": k, "name": name, "role": role,
               "ms": result.agent_timings_ms.get(k),
               "files": agent_files[k], "evidences": by_agent[k]}
              for k, name, role in AGENTS]

    # 3-4. consistency ------------------------------------------------------------
    issues = [_issue(i) for i in (store.consistency.issues if store else [])]
    bad_files = [f["name"] for f in files if f["status"] != "ok"]
    if bad_files and not any(i["check"] == "files" for i in issues):
        issues.append({"code": "unusable_files", "check": "files",
                       "text": f"Pièce(s) inexploitable(s) : {', '.join(bad_files)}."})
    failed = {i["check"] for i in issues}
    checks = [{"key": k, "label": label, "ok": k not in failed,
               "issues": [i["text"] for i in issues if i["check"] == k]}
              for k, label in CHECKS]
    other = [i["text"] for i in issues if i["check"] == "other"]

    # 5. fraud ---------------------------------------------------------------------
    score = d.fraud_score if d else (store.fraud.score if store else 0.0)
    band = fraud_mod.band(score)
    signals = [{"name": s.get("name"), "weight": s.get("weight"),
                "explanation": s.get("explanation"),
                "evidence_ids": s.get("evidence_ids", []),
                "material": bool(s.get("material"))}
               for s in (d.fraud_details if d else (store.fraud.details if store else []))]

    # 6. arbiter + clauses ----------------------------------------------------------
    try:
        clauses = {c.clause_id: {"title": c.title, "text": c.text}
                   for c in contract_agent.parse_clauses(result.contract_path or DEFAULT_CONTRACT)}
    except Exception:
        clauses = {}
    retrieval = None
    if result.retrieval:
        rt = result.retrieval
        retrieval = {"query": rt["query"], "method": rt["method"], "ms": rt["ms"], "note": rt["note"],
                     "total": len(rt["hits"]), "top": SECOND_OPINION_TOP,
                     "hybrid": rt["method"].startswith("hybrid"),
                     "contract": Path(result.contract_path or "").name,
                     "hits": rt["hits"][:6]}
    decision = None
    if d:
        decision = {
            "decision": d.decision.value, "decision_label": DECISIONS.get(d.decision.value),
            "route": d.route.value, "route_label": ROUTES.get(d.route.value),
            "amount": d.eligible_amount_eur, "explanation": d.explanation,
            "citations": d.citations, "confidence": d.confidence,
            "error_state": d.error_state.value if d.error_state else None,
            "review_reasons": d.review_reasons, "attempts": d.attempts,
            "letter": render_letter(d),
        }
    return {
        "run_id": run_id,
        "claim_id": claim.claim_id,
        "ingest": ingest,
        "agents": agents,
        "evidences": ev_list,
        "checks": {"status": store.consistency.status.value if store else None,
                   "list": checks, "other": other},
        "fraud": {"score": score, "band": band, "band_label": BANDS.get(band),
                  "thresholds": [fraud_mod.BAND_LOW_MAX, fraud_mod.BAND_REVIEW_MAX],
                  "signals": signals},
        "clauses": clauses,
        "retrieval": retrieval,
        "decision": decision,
        "error_state": result.error_state.value if result.error_state else None,
        "errors": result.errors,
        "_paths": paths,
    }
