"""Image agent: analyzes damage photos attached to the claim.

SVG files are parsed structurally (vector shapes, colors, embedded text).
Raster images go through Gemini vision when GOOGLE_API_KEY is configured;
otherwise they produce a low-confidence "not analyzed" evidence so the
pipeline stays honest about what it could not inspect.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional, Tuple

from ..ingest import ClaimInput, resolve_attachment_path
from ..schemas import Evidence
from . import llm

_RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

# Heuristic damage markers inside SVG illustrations
_DAMAGE_FILL_RE = re.compile(r"#(dc4b4b|a82222|e74c3c|c0392b|b03a2e|8b0000)", re.I)
_DAMAGE_TEXT_RE = re.compile(
    r"dommage|degat|rayure|dent|impact|damage|dent|scratch", re.I
)
_NO_DAMAGE_RE = re.compile(r"aucun dommage|sans dommage|intact|no damage", re.I)

_ZONE_PATTERNS = [
    ("pare-chocs avant", r"pare[- ]?chocs?\s+avant|front\s+bumper"),
    ("pare-chocs arriere", r"pare[- ]?chocs?\s+arriere|rear\s+bumper"),
    ("aile avant gauche", r"aile\s+avant\s+gauche"),
    ("aile avant droite", r"aile\s+avant\s+droite"),
    ("portiere avant gauche", r"portiere\s+avant\s+gauche|left\s+front\s+door"),
    ("portiere avant droite", r"portiere\s+avant\s+droite|right\s+front\s+door"),
    ("portiere arriere gauche", r"portiere\s+arriere\s+gauche"),
    ("portiere arriere droite", r"portiere\s+arriere\s+droite"),
    ("capot", r"\bcapot\b|hood\b"),
    ("toit", r"\btoit\b|roof\b"),
    ("arriere", r"\barriere\b|rear\b|back\b"),
    ("avant", r"\bavant\b|front\b"),
    ("cote", r"\bcote\b|side\b|lateral"),
]
_VIEW_PATTERNS = [
    ("face", r"vue\s+avant|front\s+view|face\b"),
    ("arriere", r"vue\s+arriere|rear\s+view|back\s+view"),
    ("cote", r"vue\s+(?:de\s+)?cote|side\s+view|lateral"),
    ("dessus", r"vue\s+(?:de\s+)?dessus|top\s+view"),
]


def _slug(stem: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")


class SvgUnreadable(Exception):
    """The SVG file could not be parsed."""


_SHAPE_TAGS = {"path", "rect", "circle", "ellipse", "polygon", "polyline",
               "line", "image", "use"}


def _svg_text_and_damage(path: Path) -> Tuple[str, int, bool, int]:
    """Return (all_text, damage_marker_count, has_damage_paint, shape_count).

    Raises SvgUnreadable when the file cannot be parsed: an unreadable image
    must never be reported as "no damage".
    """
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError, UnicodeDecodeError) as e:
        raise SvgUnreadable(str(e)) from e
    root = tree.getroot()
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    texts: List[str] = []
    damage_markers = 0
    has_damage_paint = False
    shapes = 0

    for el in root.iter():
        tag = el.tag.replace(ns, "")
        if tag in _SHAPE_TAGS:
            shapes += 1
        if tag in ("title", "desc", "text"):
            if el.text:
                texts.append(el.text)
        # damage paint: red-ish fill or dashed damage outline
        for attr in ("fill", "stroke"):
            val = el.get(attr) or ""
            if _DAMAGE_FILL_RE.search(val):
                damage_markers += 1
                has_damage_paint = True
        if el.get("stroke-dasharray") and damage_markers == 0:
            has_damage_paint = True
    return " ".join(texts), damage_markers, has_damage_paint, shapes


def _match_first(text: str, patterns) -> Optional[str]:
    for label, pat in patterns:
        if re.search(pat, text, re.I):
            return label
    return None


def _unreadable_image(path: Path, stem: str, detail: str) -> Evidence:
    """Honest degradation: the image exists but could not be read."""
    return Evidence(
        evidence_id=f"ev-image-{_slug(stem)}-unreadable",
        source_type="image",
        source_ref=f"{path.name}#unreadable",
        claim=(
            f"Piece non analysee : l'image {path.name} n'a pas pu etre lue "
            "(fichier invalide). Aucune conclusion sur les dommages."
        ),
        confidence=0.1,
        attributes={"attachment_status": "unreadable", "analysis": "unavailable",
                    "path": path.name, "detail": detail[:200]},
    )


def _low_quality_image(path: Path, stem: str) -> Evidence:
    """The SVG parses but contains nothing to analyze (no text, no shape)."""
    return Evidence(
        evidence_id=f"ev-image-{_slug(stem)}-low-quality",
        source_type="image",
        source_ref=f"{path.name}#low-quality",
        claim=(
            f"Piece non analysee : l'image {path.name} est lisible mais vide "
            "(aucune forme ni texte). Aucune conclusion sur les dommages."
        ),
        confidence=0.1,
        attributes={"attachment_status": "low_quality", "analysis": "unavailable",
                    "path": path.name},
    )


def _analyze_svg(path: Path, stem: str, att_type: str) -> Evidence:
    try:
        text, markers, has_paint, shapes = _svg_text_and_damage(path)
    except SvgUnreadable as e:
        return _unreadable_image(path, stem, str(e))
    if not text.strip() and shapes == 0:
        return _low_quality_image(path, stem)

    zone = _match_first(text, _ZONE_PATTERNS)
    view = _match_first(text, _VIEW_PATTERNS)
    explicitly_no_damage = bool(_NO_DAMAGE_RE.search(text))
    mentions_damage = bool(_DAMAGE_TEXT_RE.search(text)) or has_paint or markers > 0

    if mentions_damage and not explicitly_no_damage:
        severity = "moderate" if markers >= 2 else "minor"
        zone_label = zone or "zone non precisee"
        claim = (
            f"L'image {path.name} montre un dommage ({severity}) sur {zone_label}."
        )
        confidence = 0.8 if markers >= 2 else 0.65
    else:
        severity = "none"
        zone_label = zone or view or "vehicule"
        claim = f"L'image {path.name} ne montre pas de dommage notable ({zone_label})."
        confidence = 0.85

    attrs = {
        "zone": zone_label,
        "severity": severity,
        "view": view,
        "damage_markers": markers,
        "analysis": "svg-heuristic",
    }
    return Evidence(
        evidence_id=f"ev-image-{_slug(stem)}-{zone_label.split()[0] if zone_label else 'view'}",
        source_type="image",
        source_ref=f"{path.name}#{zone_label}",
        claim=claim,
        confidence=confidence,
        attributes=attrs,
    )


_VISION_PROMPT = (
    "You are an automobile damage assessor. Look at this image and answer with JSON only: "
    '{"damage_present": bool, "severity": "none|minor|moderate|severe", '
    '"zones": ["list of damaged car parts in English"], "description": "one sentence"}. '
    "If there is no visible vehicle damage, set damage_present=false and severity=none."
)


def _analyze_raster(path: Path, stem: str) -> Evidence:
    suffix = path.suffix.lower()
    reason, detail = "no_api_key", None
    if llm.gemini_available():
        raw = llm.analyze_image(str(path), _VISION_PROMPT)
        if raw is None:
            reason, detail = "model_unavailable", llm.last_error
        else:
            reason, detail = "invalid_model_output", raw[:200]
        # llm.generate_json only wraps generate_text; parse manually here.
        import json as _json
        data = None
        if raw:
            try:
                s, e = raw.find("{"), raw.rfind("}")
                if s != -1 and e != -1:
                    data = _json.loads(raw[s:e + 1])
            except (ValueError, _json.JSONDecodeError):
                data = None
        if isinstance(data, dict):
            zones = data.get("zones") or []
            zone_label = zones[0] if zones else "zone non precisee"
            present = bool(data.get("damage_present"))
            severity = data.get("severity", "unknown")
            return Evidence(
                evidence_id=f"ev-image-{_slug(stem)}-{_slug(str(zone_label))[:30]}",
                source_type="image",
                source_ref=f"{path.name}#vision",
                claim=(
                    f"Analyse visuelle (Gemini) : dommage {'present' if present else 'absent'}, "
                    f"severite {severity}, zones {', '.join(map(str, zones)) or 'n/a'}. "
                    f"{data.get('description', '')}"
                ),
                confidence=0.75,
                attributes={
                    "zone": zone_label, "severity": severity,
                    "zones": zones, "analysis": "gemini-vision",
                    "raw_description": data.get("description", ""),
                },
            )
    # Fallback: honest low-confidence evidence, saying WHY there is no analysis.
    # Never "no damage": an image that could not be analyzed proves nothing.
    why = {
        "no_api_key": "analyse visuelle non disponible sans cle API",
        "model_unavailable": "le service du modele de vision est indisponible",
        "invalid_model_output": "la reponse du modele de vision est invalide et a ete rejetee",
    }[reason]
    return Evidence(
        evidence_id=f"ev-image-{_slug(stem)}-unanalyzed",
        source_type="image",
        source_ref=f"{path.name}#unavailable",
        claim=f"Image {path.name} fournie mais non analysee ({why}).",
        confidence=0.2,
        attributes={"zone": "inconnu", "severity": "unknown",
                    "analysis": "unavailable", "unavailable_reason": reason,
                    "model_error": detail, "extension": suffix},
    )


def run(claim: ClaimInput) -> Tuple[List[Evidence], List[str]]:
    """Process all image attachments. Returns (evidences, errors)."""
    evidences: List[Evidence] = []
    errors: List[str] = []

    for att in claim.attachments:
        if att.type != "image":
            continue
        path = resolve_attachment_path(claim, att)
        if not path.exists():
            errors.append(f"{att.path}: missing")
            continue
        ext = path.suffix.lower()
        if ext == ".svg":
            evidences.append(_analyze_svg(path, path.stem, att.type))
        elif ext in _RASTER_EXTS:
            evidences.append(_analyze_raster(path, path.stem))
        else:
            errors.append(f"{att.path}: unsupported image type '{ext}'")
    return evidences, errors
