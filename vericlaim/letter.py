"""Decision letter generation (draft output for the adjuster)."""

from __future__ import annotations

from typing import Optional

from .schemas import DecisionOutput

_TITLES = {
    "covered": "PRISE EN CHARGE DU SINISTRE",
    "not_covered": "NON-PRISE EN CHARGE DU SINISTRE",
    "undetermined": "DOSSIER EN ATTENTE DE REVUE",
}


def render_letter(decision: DecisionOutput, recipient: str = "Assure") -> str:
    title = _TITLES.get(decision.decision.value, "DECISION SUR SINISTRE")
    lines = [
        "=" * 60,
        "VERICLAIM - PROJET DE LETTRE DE DECISION (BROUILLON)",
        "=" * 60,
        f"Dossier : {decision.claim_id}",
        f"Destinataire : {recipient}",
        "",
        f"Objet : {title}",
        "",
        decision.explanation,
        "",
        f"Routage : {decision.route.value}",
        f"Revision humaine requise : {'oui' if decision.needs_human_review else 'non'}",
        f"Score de risque fraude : {decision.fraud_score:.2f}/1.00",
    ]
    if decision.fraud_signals:
        lines.append("Signaux de fraude :")
        for s in decision.fraud_signals:
            lines.append(f"  - {s}")
    if decision.eligible_amount_eur is not None:
        lines.append(f"Montant eligible : {decision.eligible_amount_eur:g} EUR")
    lines += [
        "",
        "Citations :",
    ]
    lines += [f"  - {c}" for c in decision.citations] or ["  (aucune)"]
    lines += [
        "",
        "Ce document est un projet generes automatiquement a des fins de",
        "demonstration. Il ne constitue pas une decision d'assurance reelle.",
        "=" * 60,
    ]
    return "\n".join(lines) + "\n"
