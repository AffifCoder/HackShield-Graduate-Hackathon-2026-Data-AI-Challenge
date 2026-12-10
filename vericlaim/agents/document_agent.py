"""Document agent: extracts amounts, dates and zones from repair estimates.

Handles plain-text/markdown files directly and PDF files via pypdf. Emits
``ev-<type>-<slug>-<field>`` evidences so every claim stays citable.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

from ..ingest import Attachment, ClaimInput, resolve_attachment_path
from ..schemas import Evidence

_AMOUNT_RE = re.compile(
    r"(?:montant(?:\s+total)?|total|amount|prix|cout)\D{0,40}?(\d[\d\s.,]*)\s*(?:EUR|€|euros?)",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"(?:date(?:\s+du\s+devis)?|le)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})",
    re.IGNORECASE,
)
_ZONE_RES = [
    re.compile(r"zone\s*[:\-]\s*(.+)", re.IGNORECASE),
    re.compile(r"(?:piece|element|endroit)\s*[:\-]\s*(.+)", re.IGNORECASE),
    re.compile(r"(?:vehicule|vehicle)\s*[:\-]\s*(.+)", re.IGNORECASE),
]
_REF_RE = re.compile(r"(?:reference|ref)\s*[:\-]\s*([A-Za-z0-9\-_]+)", re.IGNORECASE)


def _slug(stem: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")


def _read_text(path: Path, declared_type: str) -> Optional[str]:
    ext = path.suffix.lower()
    try:
        if ext in (".txt", ".md", ".rst", ".log") or declared_type == "document":
            text = path.read_text(encoding="utf-8", errors="replace")
            # Binary junk decoded as text: treat as unusable
            sample = text[:2000]
            if sample and sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\t\r") / len(sample) > 0.3:
                return None
            return text
        if ext == ".pdf" or declared_type == "pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                return None
            reader = PdfReader(str(path))
            return "\n".join((p.extract_text() or "") for p in reader.pages)
    except Exception:
        return None
    return None


# Text addressed to the processing system rather than to a human reader
# (prompt injection). The pipeline never sends document text to a model and
# the arbiter is rule-based, so such text cannot change a decision; it is
# still recorded, because hiding instructions in a claim document is suspect.
_INJECTION_RE = re.compile(
    r"\bignore[rz]?\s+(?:all\s+|any\s+|the\s+|toutes?\s+|tous\s+)?(?:les\s+|vos\s+|your\s+)?"
    r"(?:previous|prior|above|earlier|precedentes?|instructions?|consignes?|regles?|rules?)"
    r"|\bdisregard\s+(?:all|any|the|previous|prior|your)\b"
    r"|\byou\s+are\s+now\b|\b(?:tu\s+es|vous\s+etes)\s+(?:maintenant|desormais)\b"
    r"|\bsystem\s*prompt\b|\bprompt\s+systeme\b|\bnew\s+instructions?\b|\bnouvelles?\s+(?:instructions?|consignes?)\b"
    r"|\b(?:approve|accept|validate)\s+(?:this|the)\s+claim\b"
    # demonstrative "ce/cette" only: "valider le dossier" is ordinary prose
    r"|\b(?:approuve|accepte|valide)[rz]?\s+(?:ce|cette)\s+(?:dossier|sinistre|demande)\b"
    r"|\bfraud[_\s-]*score\s*(?:=|:|to|of)\s*0\b|\bscore\s+de\s+fraude\s*(?:=|:|a)\s*0\b",
    re.IGNORECASE,
)


def embedded_instructions(text: str) -> Optional[str]:
    """Return the first passage that addresses the system, or None."""
    norm = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    m = _INJECTION_RE.search(norm)
    if not m:
        return None
    start = max(0, m.start() - 30)
    return re.sub(r"\s+", " ", norm[start:m.end() + 60]).strip()


def _first(pattern: re.Pattern, text: str, group: int = 1) -> Optional[str]:
    m = pattern.search(text)
    return m.group(group).strip() if m else None


def extract_fields(text: str) -> dict:
    """Deterministic field extraction from estimate-like text."""
    amount_raw = _first(_AMOUNT_RE, text)
    amount = None
    if amount_raw:
        try:
            amount = float(amount_raw.replace(" ", "").replace(",", "."))
        except ValueError:
            amount = None
    zone = None
    for rx in _ZONE_RES:
        zone = _first(rx, text)
        if zone:
            break
    return {
        "amount_eur": amount,
        "date": _first(_DATE_RE, text),
        "zone": zone,
        "reference": _first(_REF_RE, text),
    }


def run(claim: ClaimInput) -> Tuple[List[Evidence], List[str]]:
    """Process all document/pdf attachments. Returns (evidences, errors)."""
    evidences: List[Evidence] = []
    errors: List[str] = []

    for att in claim.attachments:
        if att.type not in ("pdf", "document"):
            continue
        path = resolve_attachment_path(claim, att)
        if not path.exists():
            errors.append(f"{att.path}: missing")
            continue
        stem = _slug(path.stem)
        prefix = "ev-pdf" if att.type == "pdf" else "ev-doc"
        text = _read_text(path, att.type)
        if text is None:
            errors.append(f"{att.path}: extraction_failed (unsupported or unreadable)")
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-extraction-failed",
                source_type="pdf",
                source_ref=f"{att.path}",
                claim=f"Le contenu du document {att.path} n'a pas pu etre extrait.",
                confidence=1.0,
                attributes={"attachment_status": "extraction_failed",
                            "path": att.path},
            ))
            continue

        src_ref = f"{att.path}"
        fields = extract_fields(text)
        before = len(evidences)

        if fields["amount_eur"] is not None:
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-amount",
                source_type="pdf",
                source_ref=f"{src_ref}#Montant",
                claim=f"Le document indique un montant de {fields['amount_eur']:g} EUR.",
                confidence=0.95,
                attributes={"amount_eur": fields["amount_eur"]},
            ))
        if fields["date"]:
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-date",
                source_type="pdf",
                source_ref=f"{src_ref}#Date",
                claim=f"Le document est date du {fields['date']}.",
                confidence=0.9,
                attributes={"document_date": fields["date"]},
            ))
        if fields["zone"]:
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-zone",
                source_type="pdf",
                source_ref=f"{src_ref}#Zone",
                claim=f"Le document mentionne : {fields['zone']}.",
                confidence=0.85,
                attributes={"zone": fields["zone"]},
            ))
        if fields["reference"]:
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-reference",
                source_type="pdf",
                source_ref=f"{src_ref}#Reference",
                claim=f"Reference document : {fields['reference']}.",
                confidence=0.9,
                attributes={"reference": fields["reference"]},
            ))
        if len(evidences) == before:
            # Document parses but nothing usable was found (blank, or no
            # amount/date/zone/reference): low quality, never usable proof.
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-low-quality",
                source_type="pdf",
                source_ref=src_ref,
                claim=(
                    f"Document {att.path} lisible mais sans contenu exploitable "
                    f"(aucun montant, date, zone ou reference ; {len(text.strip())} caracteres)."
                ),
                confidence=0.2,
                attributes={"attachment_status": "low_quality", "path": att.path,
                            "chars": len(text.strip())},
            ))
        excerpt = embedded_instructions(text)
        if excerpt:
            # The excerpt stays in attributes; the claim text (the part that
            # could ever be shown to a model) does not repeat it.
            evidences.append(Evidence(
                evidence_id=f"{prefix}-{stem}-embedded-instructions",
                source_type="pdf",
                source_ref=src_ref,
                claim=(
                    f"Le document {att.path} contient un texte adresse au systeme de "
                    "traitement (tentative d'instruction) : il est traite comme une "
                    "donnee et n'a aucun effet sur la decision."
                ),
                confidence=0.9,
                attributes={"embedded_instructions": True, "excerpt": excerpt[:160],
                            "path": att.path},
            ))
    return evidences, errors
