"""Perturbation tests (audit B1/B7): each perturbation of CLM-SYN-001 must
produce its OWN observable state, not merely "goes to review".

The base claim's policy is on record and the unperturbed claim is
covered/automatic, so the arbiter's safety guard cannot mask the effect.
"""

import importlib.util
from pathlib import Path

import pytest

from vericlaim.schemas import Decision, ErrorState, Route

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "perturbation", ROOT / "eval" / "perturbation.py")
perturbation = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(perturbation)


def _run(tmp_path, name):
    result = perturbation.run_variant(tmp_path, name)
    assert result.decision is not None, result.errors
    return result, result.decision


def _signal(decision, name):
    return next((s for s in decision.fraud_details if s["name"] == name), None)


def test_unperturbed_baseline_is_automatic(tmp_path):
    # Proves the harness itself does not push the claim to review.
    _, d = _run(tmp_path, "unperturbed_baseline")
    assert d.decision == Decision.COVERED
    assert d.route == Route.AUTOMATIC
    assert d.error_state is None


def test_missing_document(tmp_path):
    result, d = _run(tmp_path, "missing_document")
    assert d.route == Route.HUMAN_REVIEW
    assert d.decision == Decision.UNDETERMINED
    assert d.error_state == ErrorState.INVALID_INPUT  # incomplete dossier
    assert "C-03" in d.citations
    assert any(r.startswith("attachment_missing:") for r in d.review_reasons)
    ev_id = "ev-attachment-sample-claim-repair-estimate-txt-missing"
    assert result.evidence_store.get(ev_id) is not None
    assert ev_id in d.citations
    assert _signal(d, "missing_documents")["evidence_ids"] == [ev_id]


def test_corrupt_document(tmp_path):
    result, d = _run(tmp_path, "corrupt_document")
    # binary junk cannot be parsed -> extraction_failed (not low_quality)
    assert d.error_state == ErrorState.EXTRACTION_FAILED
    assert d.route == Route.HUMAN_REVIEW
    ev_id = "ev-doc-repair-estimate-extraction-failed"
    assert result.evidence_store.get(ev_id) is not None
    assert ev_id in d.citations
    assert _signal(d, "unusable_documents")["evidence_ids"] == [ev_id]
    assert any("extraction_failed" in e for e in result.errors)


def test_blank_document_is_low_quality(tmp_path):
    result, d = _run(tmp_path, "blank_document")
    ev_id = "ev-doc-repair-estimate-low-quality"
    ev = result.evidence_store.get(ev_id)
    assert ev is not None and ev.attributes["attachment_status"] == "low_quality"
    assert d.error_state == ErrorState.LOW_QUALITY  # parses, nothing usable
    assert d.route == Route.HUMAN_REVIEW
    assert ev_id in d.citations
    assert _signal(d, "unusable_documents")["evidence_ids"] == [ev_id]


def test_blank_image_is_low_quality(tmp_path):
    result, d = _run(tmp_path, "blank_image")
    ev_id = "ev-image-damage-left-side-low-quality"
    ev = result.evidence_store.get(ev_id)
    assert ev is not None and ev.confidence <= 0.2
    assert not any("ne montre pas de dommage" in e.claim
                   for e in result.evidence_store.evidences
                   if e.source_type.value == "image")
    assert d.error_state == ErrorState.LOW_QUALITY
    assert d.route == Route.HUMAN_REVIEW
    assert ev_id in d.citations


def test_corrupt_image_is_not_reported_as_undamaged(tmp_path):
    result, d = _run(tmp_path, "corrupt_image")
    ev_id = "ev-image-damage-left-side-unreadable"
    ev = result.evidence_store.get(ev_id)
    assert ev is not None
    assert ev.attributes["attachment_status"] == "unreadable"
    assert ev.confidence <= 0.2
    assert "non analysee" in ev.claim.lower()
    # no image evidence may claim the absence of damage
    assert not any(
        "ne montre pas de dommage" in e.claim
        for e in result.evidence_store.evidences if e.source_type.value == "image"
    )
    assert d.route == Route.HUMAN_REVIEW
    assert d.decision == Decision.UNDETERMINED
    assert d.error_state == ErrorState.EXTRACTION_FAILED
    assert ev_id in d.citations
    assert _signal(d, "unusable_documents")["evidence_ids"] == [ev_id]
    assert _signal(d, "images_not_analyzed") is None  # not double-counted


def test_contradictory_dates(tmp_path):
    result, d = _run(tmp_path, "contradictory_dates")
    assert "incident_date_after_declaration" in result.evidence_store.consistency.issues
    sig = _signal(d, "incident_after_declaration")
    assert sig is not None
    assert set(sig["evidence_ids"]) == {"ev-form-incident-date", "ev-form-declared-at"}
    assert d.route == Route.HUMAN_REVIEW
    assert d.decision == Decision.UNDETERMINED
    assert d.error_state == ErrorState.NEEDS_HUMAN_REVIEW  # no more specific cause


def test_unsupported_attachment_is_not_a_missing_file(tmp_path):
    result, d = _run(tmp_path, "unsupported_attachment")
    # ingest checks the extension before existence, so prove the case is a
    # file that is PRESENT on disk (the old perturbation pointed at no file)
    assert (tmp_path / "sample-claim" / "damage-scan.xyz").is_file()
    assert d.error_state == ErrorState.INVALID_INPUT  # unsupported file type
    assert "attachment_unsupported:../sample-claim/damage-scan.xyz" in d.review_reasons
    assert d.route == Route.HUMAN_REVIEW
    ev_id = "ev-attachment-sample-claim-damage-scan-xyz-unsupported"
    assert result.evidence_store.get(ev_id) is not None
    assert not any(
        e.attributes.get("attachment_status") == "missing"
        for e in result.evidence_store.evidences
    )
    assert _signal(d, "unusable_documents")["evidence_ids"] == [ev_id]
