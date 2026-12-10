"""Pydantic schemas mirroring contracts/evidence-store.schema.json plus pipeline I/O."""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

EVIDENCE_ID_PATTERN = re.compile(r"^ev-[a-z0-9-]+$")


class SourceType(str, Enum):
    FORM = "form"
    IMAGE = "image"
    PDF = "pdf"
    AUDIO = "audio"
    CONTRACT = "contract"


class Evidence(BaseModel):
    evidence_id: str = Field(pattern=r"^ev-[a-z0-9-]+$")
    source_type: SourceType
    source_ref: Optional[str] = None
    claim: str
    confidence: float = Field(ge=0.0, le=1.0)
    attributes: Dict[str, Any] = Field(default_factory=dict)


def attachment_status(e: "Evidence") -> Optional[str]:
    """Status of an attachment-problem evidence ("missing", "unreadable",
    "unsupported", "extraction_failed", "low_quality"), or None for ordinary
    evidence."""
    return e.attributes.get("attachment_status")


class FraudReport(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    signals: List[str] = Field(default_factory=list)
    # Structured signals: each carries weight, explanation and supporting evidence ids.
    details: List[Dict[str, Any]] = Field(default_factory=list)


class ConsistencyStatus(str, Enum):
    CONSISTENT = "consistent"
    AMBIGUOUS = "ambiguous"
    INCONSISTENT = "inconsistent"


class ConsistencyReport(BaseModel):
    status: ConsistencyStatus
    issues: List[str] = Field(default_factory=list)


class EvidenceStore(BaseModel):
    claim_id: str
    domain: str = "auto"
    evidences: List[Evidence] = Field(default_factory=list)
    fraud: FraudReport = Field(default_factory=lambda: FraudReport(score=0.0))
    consistency: ConsistencyReport = Field(
        default_factory=lambda: ConsistencyReport(status=ConsistencyStatus.CONSISTENT)
    )

    def evidence_ids(self) -> set:
        return {e.evidence_id for e in self.evidences}

    def get(self, evidence_id: str) -> Optional[Evidence]:
        for e in self.evidences:
            if e.evidence_id == evidence_id:
                return e
        return None


class Attachment(BaseModel):
    type: str  # image | pdf | audio | document | other
    path: str


class Incident(BaseModel):
    date: Optional[str] = None
    type: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    estimated_amount_eur: Optional[float] = None


class PolicyRef(BaseModel):
    policy_id: Optional[str] = None
    coverage: Optional[str] = None
    deductible_eur: Optional[float] = None


class ClaimInput(BaseModel):
    """Normalized claim form regardless of source file layout."""

    claim_id: str
    domain: str = "auto"
    declared_at: Optional[str] = None
    incident: Incident = Field(default_factory=Incident)
    policy: PolicyRef = Field(default_factory=PolicyRef)
    attachments: List[Attachment] = Field(default_factory=list)
    reported_by: Optional[str] = None
    base_dir: Optional[str] = None

    @field_validator("claim_id")
    @classmethod
    def _claim_id_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("claim_id must be a non-empty string")
        return v.strip()


class Decision(str, Enum):
    COVERED = "covered"
    NOT_COVERED = "not_covered"
    UNDETERMINED = "undetermined"


class Route(str, Enum):
    AUTOMATIC = "automatic"
    HUMAN_REVIEW = "human_review"
    FRAUD_REVIEW = "fraud_review"


class ErrorState(str, Enum):
    INVALID_INPUT = "invalid_input"
    LOW_QUALITY = "low_quality"
    EXTRACTION_FAILED = "extraction_failed"
    CITATION_INVALID = "citation_invalid"
    NEEDS_HUMAN_REVIEW = "needs_human_review"


class DecisionOutput(BaseModel):
    claim_id: str
    decision: Decision
    route: Route
    fraud_score: float = Field(ge=0.0, le=1.0)
    fraud_signals: List[str] = Field(default_factory=list)
    fraud_details: List[Dict[str, Any]] = Field(default_factory=list)
    eligible_amount_eur: Optional[float] = None
    citations: List[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human_review: bool = False
    explanation: str = ""
    error_state: Optional[ErrorState] = None
    review_reasons: List[str] = Field(default_factory=list)
    # Arbiter outputs produced for this decision: > 1 means earlier outputs
    # had invalid citations and were rejected, then regenerated.
    attempts: int = Field(default=1, ge=1)


class Clause(BaseModel):
    clause_id: str  # e.g. "C-01"
    title: str
    text: str


class PipelineResult(BaseModel):
    claim: ClaimInput
    evidence_store: Optional[EvidenceStore] = None
    decision: Optional[DecisionOutput] = None
    error_state: Optional[ErrorState] = None
    errors: List[str] = Field(default_factory=list)
    # wall time of each specialist agent (they run in parallel)
    agent_timings_ms: Dict[str, float] = Field(default_factory=dict)
    # clause search over the contract (retrieval.py) and the contract used
    retrieval: Optional[Dict[str, Any]] = None
    contract_path: Optional[str] = None
