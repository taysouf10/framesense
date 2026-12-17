"""Rule definition (stored as JSON) and capability validation."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Metric = Literal["count", "max_dwell_s", "fallen_count", "zone_diff"]
Operator = Literal[">", ">=", "<", "<=", "==", "!="]

METRICS_HELP = {
    "count": "number of people in the zone (or in the whole image when no zone is given)",
    "max_dwell_s": "time (seconds) spent in the zone by the person who has been there the longest",
    "fallen_count": "number of people whose posture looks like a fall",
    "zone_diff": "share (0 to 1) of the zone that looks different from its reference image",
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
    max_parallel: int = Field(default=1, ge=1, le=64)  # AI requests of this rule that may run at the same time
    # Continuous coverage of each person: one clip every recheck_s from the moment they appear, plus a
    # last clip when they leave, so that no moment in which a person is visible goes unexamined.
    windowed: bool = False


class RuleDef(BaseModel):
    # All must hold (AND). May be empty for a rule that is only a question to the AI about the
    # picture (a vehicle, an object, the state of a place): the picture is then examined all the time.
    conditions: list[Condition] = Field(default_factory=list)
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
            errors.append(f"Zone \"{c.zone}\" does not exist on this camera.")
        if c.metric in ("max_dwell_s", "zone_diff") and not c.zone:
            errors.append(f"Metric \"{c.metric}\" needs a zone.")
        if c.metric == "zone_diff":
            warnings.append(f"Zone \"{c.zone}\" needs a reference image (its normal state).")
    v = definition.vlm
    if not definition.conditions and not (v and v.required):
        errors.append("A rule needs at least one condition, or a question that the AI must confirm.")
    if v:
        if v.scope == "zone" and (not v.zone or v.zone not in names):
            errors.append("AI analysis of a zone needs an existing zone.")
        if v.scope == "person" and not any(c.metric in ("max_dwell_s", "fallen_count") for c in definition.conditions):
            errors.append("AI analysis of a person needs a max_dwell_s or fallen_count condition.")
        if not ai_configured:
            (errors if v.required else warnings).append(
                "No multimodal AI engine is configured"
                + (": this rule cannot raise alerts." if v.required else ": alerts are raised without AI confirmation.")
            )
    return {"valid": not errors, "errors": errors, "warnings": warnings}
