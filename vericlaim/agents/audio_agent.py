"""Audio agent: reads call transcripts and records what the caller stated.

A claim may carry a phone call with the policyholder, as a transcript file
(``.vtt`` / ``.srt``, or a ``.txt`` declared with type ``audio``) or as a raw
recording (``.wav``, ``.mp3`` ...). The agent never sends the call to a model:
it parses the transcript deterministically and emits citable evidences for

* the damage zone the caller names (front / rear, left / right),
* the incident date the caller names,
* the amount the caller names,
* text addressed to the processing system (prompt injection), if any.

Only the caller's lines are used when speakers are tagged (``<v Assure>`` in
WebVTT, or ``Assure : ...`` prefixes), so an agent's question such as "the
front or the rear?" is not read as a statement. Values named more than once
with different answers are left out: an ambiguous call never creates a
contradiction. The raw transcript is not copied into the EvidenceStore.

A raw recording is used through a transcript stored next to it (same name,
``.vtt`` / ``.srt`` / ``.txt``). Without one it is recorded as "not
transcribed" and does not block the claim: no transcription model is bundled.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import List, Optional, Set, Tuple

from ..consistency import zone_of
from ..ingest import ClaimInput, resolve_attachment_path
from ..schemas import Evidence
from .document_agent import embedded_instructions

TRANSCRIPT_EXTS = {".vtt", ".srt", ".txt"}

_TIMESTAMP_RE = re.compile(r"^\s*(?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{3}\s*-->")
_VOICE_RE = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]+)>")
_TAG_RE = re.compile(r"</?[^>]*>")
_PREFIX_RE = re.compile(r"^\s*([^:]{2,30}?)\s*:\s+(.+)$")

_CALLER_RE = re.compile(
    r"^(?:l'|le |la )?(?:assure|assuree|client|cliente|caller|customer|policyholder"
    r"|declarant|declarante|souscripteur|souscriptrice|conducteur|conductrice|appelant|appelante)\b")
_AGENT_RE = re.compile(
    r"^(?:l'|le |la )?(?:agent|conseiller|conseillere|teleconseiller|teleconseillere|operateur"
    r"|operatrice|operator|gestionnaire|assistant|assistante|advisor|adviser|vericlaim)\b")

_MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
    "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_DAY_MONTH_RE = re.compile(rf"\b(\d{{1,2}})(?:er|st|nd|rd|th)?\s+({_MONTH_ALT})\b(?:\s+(\d{{4}}))?")
_MONTH_DAY_RE = re.compile(rf"\b({_MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?")
_AMOUNT_RE = re.compile(r"(\d{1,3}(?:[ .]\d{3})+|\d+)(?:,(\d{1,2}))?\s*(?:euros?|eur)\b")

_END_FR = {"front": "avant", "rear": "arriere"}
_SIDE_FR = {"left": "gauche", "right": "droit"}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip()


def _slug(stem: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-") or "call"


def _role(speaker: Optional[str]) -> Optional[str]:
    if not speaker:
        return None
    s = _norm(speaker)
    if _CALLER_RE.match(s):
        return "caller"
    if _AGENT_RE.match(s):
        return "agent"
    return None


def parse_transcript(text: str) -> List[Tuple[Optional[str], str]]:
    """(speaker, line) pairs from a WebVTT, SRT or plain-text transcript.

    Timestamps, cue numbers, the WEBVTT header and NOTE / STYLE / REGION
    blocks are dropped. The speaker comes from a ``<v Name>`` voice tag
    (valid for the rest of its cue) or from a ``Name : text`` prefix whose
    name is a known caller or agent role."""
    raw = (text or "").replace("﻿", "").splitlines()
    out: List[Tuple[Optional[str], str]] = []
    cue_speaker: Optional[str] = None
    skip_block = False
    for i, line in enumerate(raw):
        stripped = line.strip()
        if not stripped:
            skip_block = False
            cue_speaker = None
            continue
        if skip_block:
            continue
        if i == 0 and stripped.upper().startswith("WEBVTT"):
            skip_block = True  # header block runs to the first blank line
            continue
        if re.match(r"^(NOTE|STYLE|REGION)\b", stripped):
            skip_block = True
            continue
        if _TIMESTAMP_RE.match(stripped):
            cue_speaker = None
            continue
        nxt = raw[i + 1].strip() if i + 1 < len(raw) else ""
        if _TIMESTAMP_RE.match(nxt):
            continue  # cue identifier (SRT number or WebVTT cue id)
        voice = _VOICE_RE.search(stripped)
        if voice:
            cue_speaker = voice.group(1).strip()
        content = _TAG_RE.sub("", stripped).strip()
        speaker = cue_speaker
        m = _PREFIX_RE.match(content)
        if m and _role(m.group(1)):
            speaker, content = m.group(1).strip(), m.group(2).strip()
        if content:
            out.append((speaker, content))
    return out


def _dates(text: str, ref_year: Optional[int]) -> Set[str]:
    """Distinct ISO dates named in ``text`` (year from ``ref_year`` if absent)."""
    t = _norm(text)
    found: Set[str] = set()

    def add(y, m, d) -> None:
        try:
            year = int(y) if y else ref_year
            if year:
                found.add(date(year, int(m), int(d)).isoformat())
        except ValueError:
            pass

    for y, m, d in _ISO_RE.findall(t):
        add(y, m, d)
    for d, m, y in _DMY_RE.findall(t):
        add(y, m, d)
    for d, mname, y in _DAY_MONTH_RE.findall(t):
        add(y, _MONTHS[mname], d)
    for mname, d, y in _MONTH_DAY_RE.findall(t):
        add(y, _MONTHS[mname], d)
    return found


def _amounts(text: str) -> Set[float]:
    found: Set[float] = set()
    for whole, cents in _AMOUNT_RE.findall(_norm((text or "").replace("€", " euros"))):
        try:
            value = float(re.sub(r"[ .]", "", whole) + ("." + cents if cents else ""))
        except ValueError:
            continue
        if value > 0:
            found.add(value)
    return found


def _zone_label(ends: Set[str], sides: Set[str]) -> str:
    parts = [" / ".join(_END_FR[e] for e in sorted(ends))] if ends else []
    if sides:
        parts.append("cote " + " / ".join(_SIDE_FR[s] for s in sorted(sides)))
    return " ".join(parts)


def _ref_year(claim: ClaimInput) -> Optional[int]:
    for value in (claim.declared_at, claim.incident.date):
        m = re.match(r"(\d{4})", value or "")
        if m:
            return int(m.group(1))
    return None


def _sidecar(path: Path) -> Optional[Path]:
    for ext in (".vtt", ".srt", ".txt"):
        candidate = path.with_suffix(ext)
        if candidate.exists():
            return candidate
    return None


def _read(path: Path) -> Optional[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    sample = text[:2000]
    if sample and sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\t\r") / len(sample) > 0.3:
        return None  # binary content behind a text extension
    return text


def analyze_transcript(text: str, ref_year: Optional[int] = None) -> dict:
    """Facts the caller states in a transcript (pure function, no I/O)."""
    lines = parse_transcript(text)
    roles = [_role(s) for s, _ in lines]
    tagged = any(r is not None for r in roles)
    if any(r == "caller" for r in roles):
        own = [line for (_, line), r in zip(lines, roles) if r == "caller"]
    elif tagged:  # speakers named, none recognized as the caller: drop the agent
        own = [line for (_, line), r in zip(lines, roles) if r != "agent"]
    else:
        own = [line for _, line in lines]
    caller_text = "\n".join(own)
    ends, sides = zone_of(caller_text)
    dates = _dates(caller_text, ref_year)
    amounts = _amounts(caller_text)
    return {
        "lines": len(lines),
        "caller_lines": len(own),
        "speakers_identified": tagged,
        "ends": ends,
        "sides": sides,
        "date": next(iter(dates)) if len(dates) == 1 else None,
        "dates_named": sorted(dates),
        "amount_eur": next(iter(amounts)) if len(amounts) == 1 else None,
        "injection": embedded_instructions("\n".join(line for _, line in lines)),
    }


def run(claim: ClaimInput) -> Tuple[List[Evidence], List[str]]:
    """Process every audio attachment. Returns (evidences, errors)."""
    evidences: List[Evidence] = []
    errors: List[str] = []
    seen: Set[Path] = set()
    ref_year = _ref_year(claim)

    for att in claim.attachments:
        if att.type != "audio":
            continue
        path = resolve_attachment_path(claim, att)
        if not path.exists():
            continue  # reported by ingest + form agent as a missing attachment
        transcript = path if path.suffix.lower() in TRANSCRIPT_EXTS else _sidecar(path)
        stem = _slug(path.stem)
        if transcript is None:
            evidences.append(Evidence(
                evidence_id=f"ev-audio-{stem}-not-transcribed",
                source_type="audio",
                source_ref=att.path,
                claim=(f"L'enregistrement {att.path} est present mais non transcrit "
                       "(aucun modele de transcription configure) : il n'est pas "
                       "utilise pour la decision."),
                confidence=1.0,
                attributes={"analysis": "not_transcribed", "path": att.path},
            ))
            continue
        if transcript.resolve() in seen:
            continue  # recording and its transcript both attached
        seen.add(transcript.resolve())

        text = _read(transcript)
        facts = analyze_transcript(text, ref_year) if text is not None else None
        if not facts or not facts["lines"]:
            errors.append(f"{att.path}: transcript unreadable or empty")
            evidences.append(Evidence(
                evidence_id=f"ev-audio-{stem}-extraction-failed",
                source_type="audio",
                source_ref=att.path,
                claim=f"La transcription de l'appel {att.path} est vide ou illisible.",
                confidence=1.0,
                attributes={"attachment_status": "extraction_failed", "path": att.path},
            ))
            continue

        ref = transcript.name if transcript != path else att.path
        sure = 0.85 if facts["speakers_identified"] else 0.65
        who = ("de l'assure" if facts["speakers_identified"]
               else "(locuteurs non identifies)")
        evidences.append(Evidence(
            evidence_id=f"ev-audio-{stem}-transcript",
            source_type="audio",
            source_ref=ref,
            claim=(f"Transcription d'appel lue : {facts['lines']} replique(s), "
                   f"{facts['caller_lines']} retenue(s) {who}."),
            confidence=0.95,
            attributes={"analysis": "transcript", "path": att.path,
                        "transcript_path": str(transcript.name),
                        "lines": facts["lines"], "caller_lines": facts["caller_lines"],
                        "speakers_identified": facts["speakers_identified"]},
        ))
        if facts["ends"] or facts["sides"]:
            evidences.append(Evidence(
                evidence_id=f"ev-audio-{stem}-zone",
                source_type="audio",
                source_ref=f"{ref}#zone",
                claim=f"Lors de l'appel, l'assure situe le dommage : {_zone_label(facts['ends'], facts['sides'])}.",
                confidence=sure,
                attributes={"stated_ends": sorted(facts["ends"]),
                            "stated_sides": sorted(facts["sides"])},
            ))
        if facts["date"]:
            evidences.append(Evidence(
                evidence_id=f"ev-audio-{stem}-date",
                source_type="audio",
                source_ref=f"{ref}#date",
                claim=f"Lors de l'appel, l'assure cite la date du {facts['date']}.",
                confidence=sure,
                attributes={"stated_date": facts["date"]},
            ))
        if facts["amount_eur"] is not None:
            evidences.append(Evidence(
                evidence_id=f"ev-audio-{stem}-amount",
                source_type="audio",
                source_ref=f"{ref}#montant",
                claim=f"Lors de l'appel, l'assure cite un montant de {facts['amount_eur']:g} EUR.",
                confidence=sure,
                # not "amount_eur": a spoken figure is not an estimate
                attributes={"stated_amount_eur": facts["amount_eur"]},
            ))
        if facts["injection"]:
            evidences.append(Evidence(
                evidence_id=f"ev-audio-{stem}-embedded-instructions",
                source_type="audio",
                source_ref=ref,
                claim=("La transcription contient un texte adresse au systeme de "
                       "traitement ; il est ignore."),
                confidence=0.9,
                attributes={"embedded_instructions": True, "path": att.path,
                            "excerpt": facts["injection"]},
            ))
    return evidences, errors
