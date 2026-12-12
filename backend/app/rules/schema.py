"""Rule definition (stored as JSON) and capability validation."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Metric = Literal["count", "max_dwell_s", "fallen_count", "zone_diff"]
Operator = Literal[">", ">=", "<", "<=", "==", "!="]

METRICS_HELP = {
    "count": "nombre de personnes dans la zone (ou dans l'image si aucune zone)",
    "max_dwell_s": "durée de présence (secondes) de la personne présente depuis le plus longtemps dans la zone",
    "fallen_count": "nombre de personnes dont la posture ressemble à une chute",
    "zone_diff": "part (0 à 1) de la zone visuellement différente de son image de référence",
}


class Condition(BaseModel):
    metric: Metric
    zone: Optional[str] = None
    op: Operator = ">"
    value: float


class VlmStep(BaseModel):
    """Contextual analysis by the multimodal model once the conditions hold."""
    prompt: str
    scope: Literal["frame", "zone", "person"] = "frame"
    zone: Optional[str] = None                  # for scope == "zone"
    frames: int = Field(default=1, ge=1, le=8)  # number of images sent
    span_s: float = Field(default=0, ge=0, le=20)   # time window covered by the images
    min_confidence: float = Field(default=0.6, ge=0, le=1)
    required: bool = False     # True: never alert without a positive AI answer
    recheck_s: float = Field(default=10, ge=1)  # wait before asking again about the same person
    min_interval_s: float = Field(default=3, ge=0)  # minimum time between two AI requests of this rule
    max_parallel: int = Field(default=1, ge=1, le=4)  # AI requests of this rule that may run at the same time


class RuleDef(BaseModel):
    conditions: list[Condition] = Field(min_length=1)   # all must hold (AND)
    duration_s: float = Field(default=0, ge=0)           # ... continuously for this long
    vlm: Optional[VlmStep] = None
    cooldown_s: float = Field(default=60, ge=0)          # deduplication window
    severity: Literal["info", "warning", "critical"] = "warning"
    requires_review: bool = False                         # human verification mandatory
    message: str = ""


def validate_rule(definition: RuleDef, zones: list[dict], ai_configured: bool) -> dict:
    """Check that the platform can actually execute the rule on this camera."""
    errors: list[str] = []
    warnings: list[str] = []
    names = {z["name"] for z in zones}
    for c in definition.conditions:
        if c.zone and c.zone not in names:
            errors.append(f"La zone « {c.zone} » n'existe pas sur cette caméra.")
        if c.metric in ("max_dwell_s", "zone_diff") and not c.zone:
            errors.append(f"La métrique « {c.metric} » nécessite une zone.")
        if c.metric == "zone_diff":
            warnings.append(f"La zone « {c.zone} » doit avoir une image de référence (état normal).")
    v = definition.vlm
    if v:
        if v.scope == "zone" and (not v.zone or v.zone not in names):
            errors.append("L'analyse IA sur une zone nécessite une zone existante.")
        if v.scope == "person" and not any(c.metric in ("max_dwell_s", "fallen_count") for c in definition.conditions):
            errors.append("L'analyse IA centrée sur une personne nécessite une condition max_dwell_s ou fallen_count.")
        if not ai_configured:
            (errors if v.required else warnings).append(
                "Aucun moteur IA multimodal n'est configuré"
                + (" : cette règle ne peut pas produire d'alerte." if v.required else " : alertes émises sans confirmation IA.")
            )
    return {"valid": not errors, "errors": errors, "warnings": warnings}
