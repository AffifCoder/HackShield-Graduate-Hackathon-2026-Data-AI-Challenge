"""Claim ingestion and validation.

Accepts either a claim folder containing ``claim.json`` (sample-claim format),
a JSON file with a single claim, or an entry inside a claims array such as
``data/synthetic-dataset/claims.json``. Produces a normalized :class:`ClaimInput`
and reports attachment problems without crashing the pipeline.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from .schemas import Attachment, ClaimInput, ErrorState, Incident, PolicyRef

IMAGE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
PDF_EXTS = {".pdf"}
DOC_EXTS = {".txt", ".md", ".docx", ".doc", ".rtf"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
# Call transcripts (WebVTT / SubRip) are read by the audio agent.
TRANSCRIPT_EXTS = {".vtt", ".srt"}

SUPPORTED_EXTS = IMAGE_EXTS | PDF_EXTS | DOC_EXTS | AUDIO_EXTS | TRANSCRIPT_EXTS

# Attachment type hints -> canonical type used by agents
_EXT_TO_TYPE = {}
for _e in IMAGE_EXTS:
    _EXT_TO_TYPE[_e] = "image"
for _e in PDF_EXTS:
    _EXT_TO_TYPE[_e] = "pdf"
for _e in DOC_EXTS:
    _EXT_TO_TYPE[_e] = "document"
for _e in AUDIO_EXTS | TRANSCRIPT_EXTS:
    _EXT_TO_TYPE[_e] = "audio"


class IngestError(Exception):
    """Raised when the claim itself cannot be loaded or is fundamentally invalid."""

    def __init__(self, error_state: ErrorState, message: str):
        super().__init__(message)
        self.error_state = error_state
        self.message = message


@dataclass
class AttachmentIssue:
    path: str
    status: str  # "ok" | "missing" | "unreadable" | "unsupported_type"
    detail: str = ""


@dataclass
class LoadedClaim:
    claim: ClaimInput
    issues: List[AttachmentIssue] = field(default_factory=list)


def _attachment_type(raw_type: Optional[str], path: str) -> str:
    """Resolve the declared attachment type, falling back to the file extension."""
    if raw_type:
        t = raw_type.lower()
        if t in ("image", "pdf", "document", "doc", "audio", "other"):
            return "document" if t == "doc" else t
    ext = Path(path).suffix.lower()
    return _EXT_TO_TYPE.get(ext, "other")


def _normalize_claim(data: dict, base_dir: str) -> ClaimInput:
    """Normalize both known claim layouts into ClaimInput."""
    incident_raw = data.get("incident") or {}
    policy_raw = data.get("policy") or {}

    # sample-claim layout keeps amount inside incident; synthetic layout keeps it top-level
    amount = incident_raw.get("estimated_amount_eur", data.get("estimated_amount_eur"))

    attachments: List[Attachment] = []
    raw_attachments = data.get("attachments") or []
    for att in raw_attachments:
        if isinstance(att, str):
            attachments.append(Attachment(type=_attachment_type(None, att), path=att))
        elif isinstance(att, dict):
            path = att.get("path", "")
            attachments.append(
                Attachment(type=_attachment_type(att.get("type"), path), path=path)
            )

    claim_id = data.get("claim_id")
    if not claim_id:
        raise IngestError(ErrorState.INVALID_INPUT, "claim file has no claim_id")

    return ClaimInput(
        claim_id=str(claim_id),
        domain=data.get("domain", "auto"),
        declared_at=data.get("declared_at"),
        incident=Incident(
            date=incident_raw.get("date"),
            type=incident_raw.get("type"),
            location=incident_raw.get("location"),
            description=incident_raw.get("description"),
            estimated_amount_eur=amount,
        ),
        policy=PolicyRef(
            policy_id=policy_raw.get("policy_id") or data.get("policy_id"),
            coverage=policy_raw.get("coverage"),
            deductible_eur=policy_raw.get("deductible_eur"),
        ),
        attachments=attachments,
        reported_by=data.get("reported_by"),
        base_dir=base_dir,
    )


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise IngestError(
            ErrorState.INVALID_INPUT, f"{path} is not valid JSON: {e}"
        ) from e
    except OSError as e:
        raise IngestError(ErrorState.INVALID_INPUT, f"cannot read {path}: {e}") from e


def load_claim(source: str, claim_id: Optional[str] = None) -> LoadedClaim:
    """Load and normalize a claim.

    ``source`` may be:
      - a directory containing ``claim.json``
      - a path to a JSON file holding one claim object or a list of claims
      - (with ``claim_id``) a claims array file such as claims.json
    """
    src = Path(source)
    if src.is_dir():
        candidate = src / "claim.json"
        if not candidate.exists():
            raise IngestError(
                ErrorState.INVALID_INPUT, f"no claim.json found in {src}"
            )
        data = _read_json(candidate)
        return LoadedClaim(claim=_normalize_claim(data, str(src.resolve())))

    if not src.exists():
        raise IngestError(ErrorState.INVALID_INPUT, f"path does not exist: {src}")

    data = _read_json(src)
    base_dir = str(src.parent.resolve())

    if isinstance(data, list):
        if claim_id is None:
            raise IngestError(
                ErrorState.INVALID_INPUT,
                "claims file contains a list; pass claim_id to select one",
            )
        matches = [c for c in data if str(c.get("claim_id")) == str(claim_id)]
        if not matches:
            raise IngestError(
                ErrorState.INVALID_INPUT, f"claim_id {claim_id} not found in {src}"
            )
        data = matches[0]
    elif claim_id is not None and str(data.get("claim_id")) != str(claim_id):
        raise IngestError(
            ErrorState.INVALID_INPUT,
            f"claim_id mismatch: file has {data.get('claim_id')}, requested {claim_id}",
        )

    if not isinstance(data, dict):
        raise IngestError(ErrorState.INVALID_INPUT, f"unexpected JSON shape in {src}")

    return LoadedClaim(claim=_normalize_claim(data, base_dir))


def resolve_attachment_path(claim: ClaimInput, att: Attachment) -> Path:
    p = Path(att.path)
    if p.is_absolute():
        return p
    base = claim.base_dir or "."
    return (Path(base) / p).resolve()


def check_attachments(claim: ClaimInput) -> List[AttachmentIssue]:
    """Verify every declared attachment exists, is readable and has a supported type."""
    issues: List[AttachmentIssue] = []
    for att in claim.attachments:
        path = resolve_attachment_path(claim, att)
        if att.type == "other" or Path(att.path).suffix.lower() not in SUPPORTED_EXTS:
            issues.append(
                AttachmentIssue(att.path, "unsupported_type",
                                f"extension '{Path(att.path).suffix}' is not supported")
            )
            continue
        if not path.exists():
            issues.append(AttachmentIssue(att.path, "missing", "file not found"))
            continue
        if not os.access(path, os.R_OK):
            issues.append(AttachmentIssue(att.path, "unreadable", "permission denied"))
            continue
        issues.append(AttachmentIssue(att.path, "ok"))
    return issues


def load_claim_bundle(source: str, claim_id: Optional[str] = None) -> LoadedClaim:
    """Load a claim and validate its attachments in one call."""
    loaded = load_claim(source, claim_id)
    loaded.issues = check_attachments(loaded.claim)
    return loaded
