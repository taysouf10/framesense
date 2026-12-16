"""Ready-made rules for the six POC use cases."""
from __future__ import annotations

from .schema import Condition, RuleDef, VlmStep

PRESETS: dict[str, dict] = {
    "CAI-01": {
        "name": "Open till without cashier",
        "domain": "Tills",
        "description": "A customer is waiting at an open till while no cashier is at their post.",
        "zones": [
            {"role": "cashier", "label": "Cashier position", "anchor": "center"},
            {"role": "customer", "label": "Customer area in front of the till", "anchor": "feet"},
        ],
        "params": {"duration_s": 30},
    },
    "CAI-02": {
        "name": "Queue saturation",
        "domain": "Tills",
        "description": "Too many customers in the queue for a continuous period.",
        "zones": [{"role": "queue", "label": "Queue", "anchor": "feet"}],
        "params": {"max_people": 5, "duration_s": 20},
    },
    "CAI-03": {
        "name": "Excessive waiting time",
        "domain": "Tills",
        "description": "A customer stays in the queue longer than the limit.",
        "zones": [{"role": "queue", "label": "Queue", "anchor": "feet"}],
        "params": {"max_wait_s": 300},
    },
    "VOL-01": {
        "name": "Product hidden in a pocket, clothing or personal bag",
        "domain": "Theft suspicion",
        "description": "AI analysis of each person standing in front of a shelf. Human review is mandatory.",
        "zones": [{"role": "shelf", "label": "Aisle in front of the shelf", "anchor": "feet"}],
        "params": {},
    },
    "SEC-01": {
        "name": "Person falling",
        "domain": "Safety",
        "description": "Fall posture detected, confirmed by the AI model when it is available.",
        "zones": [],
        "params": {"duration_s": 2},
    },
    "RAY-01": {
        "name": "Empty product slot",
        "domain": "Shelves",
        "description": "The slot stays different from its reference image (full shelf).",
        "zones": [{"role": "slot", "label": "Product slot", "anchor": "center"}],
        "params": {"min_change": 0.3, "duration_s": 60},
    },
}


# How often each person is examined for VOL-01, by kind of source.
#   live: a camera. One clip of the last 3 s per person every 2 s; if the model is busy the person is
#         looked at on a later frame, because a live stream cannot wait.
#   scan: an uploaded video. Back-to-back 2 s clips of each person (3 s with the overlap), nothing is
#         dropped: the scan waits for the model instead.
# 8 images over 3 s is one image every 0.4 s: a hand going to a pocket takes about that long.
VOL01_PACING = {
    "live": {"recheck_s": 2.0, "span_s": 3.0, "frames": 8, "min_interval_s": 0.0, "max_parallel": 4},
    "scan": {"recheck_s": 2.0, "span_s": 3.0, "frames": 8, "min_interval_s": 0.0, "max_parallel": 64},
}

# The question asked for VOL-01. Every alert goes to a human, so it asks for what is likely, not for
# what is certain: on security footage the item itself is rarely seen clearly.
VOL01_PROMPT = (
    "These images are consecutive moments, in order, of one person in a store, taken from a security camera. "
    "Decide whether the person hides merchandise on themselves: puts or slips an item into a pocket, "
    "inside or under their clothing (jacket, coat, trousers, waistband, sleeve), or into a bag they carry "
    "or brought with them (handbag, backpack, shoulder bag, plastic bag, carrier bag, tote bag, pushchair), "
    "rather than into a store basket or trolley. "
    "Security footage is blurry and the item is often small or hidden by the hand, so judge from the movement: "
    "a hand that goes from a shelf, or from holding an item, to a pocket, under clothing or into their own bag; "
    "or an item that is in the hand in one image and gone in a later one without having been put back. "
    "Answer detected=true when such a concealment is likely, even if the item itself cannot be seen clearly. "
    "Answer detected=false when the person only walks, looks, holds or puts back products, or uses a store "
    "basket or trolley. Give as confidence how likely the concealment is."
)


def build_preset(use_case: str, zones: dict[str, str], params: dict) -> RuleDef:
    """Build the rule definition of a preset from the chosen zones and thresholds."""
    spec = PRESETS[use_case]
    p = {**spec["params"], **{k: v for k, v in (params or {}).items() if v is not None}}
    z = lambda role: zones[role]  # noqa: E731  (KeyError -> missing zone, handled by the API)

    if use_case == "CAI-01":
        return RuleDef(
            conditions=[Condition(metric="count", zone=z("cashier"), op="==", value=0),
                        Condition(metric="count", zone=z("customer"), op=">=", value=1)],
            duration_s=p["duration_s"], cooldown_s=120, severity="warning",
            message="Customer at an open till with no cashier.")
    if use_case == "CAI-02":
        return RuleDef(
            conditions=[Condition(metric="count", zone=z("queue"), op=">", value=p["max_people"])],
            duration_s=p["duration_s"], cooldown_s=120, severity="warning",
            message="Queue saturated: too many customers waiting.")
    if use_case == "CAI-03":
        return RuleDef(
            conditions=[Condition(metric="max_dwell_s", zone=z("queue"), op=">", value=p["max_wait_s"])],
            cooldown_s=300, severity="warning",
            message="A customer has been waiting in the queue longer than the limit.")
    if use_case == "VOL-01":
        return RuleDef(
            # everyone tracked in the zone is examined, from the moment they appear
            conditions=[Condition(metric="max_dwell_s", zone=z("shelf"), op=">=", value=0)],
            vlm=VlmStep(
                prompt=VOL01_PROMPT,
                scope="person", min_confidence=0.5, required=True, windowed=True, **VOL01_PACING["live"]),
            cooldown_s=60, severity="critical", requires_review=True,
            message="Suspicion: product hidden in a pocket, clothing or personal bag. To be verified by an operator.")
    if use_case == "SEC-01":
        return RuleDef(
            conditions=[Condition(metric="fallen_count", op=">=", value=1)],
            duration_s=p["duration_s"],
            vlm=VlmStep(
                prompt=("Has a person fallen or are they lying on the floor in these images? "
                        "Answer detected=false if they are only bending, crouching or sitting."),
                scope="person", frames=3, span_s=2, min_confidence=0.6, required=False, recheck_s=5),
            cooldown_s=60, severity="critical",
            message="Person fall detected.")
    if use_case == "RAY-01":
        return RuleDef(
            conditions=[Condition(metric="zone_diff", zone=z("slot"), op=">", value=p["min_change"])],
            duration_s=p["duration_s"],
            vlm=VlmStep(
                prompt=("This image shows a slot on a store shelf. Is the slot empty "
                        "(no product left, only the back or the shelf visible)?"),
                scope="zone", zone=z("slot"), frames=1, min_confidence=0.6, required=False, recheck_s=30),
            cooldown_s=600, severity="info",
            message="Empty product slot.")
    raise KeyError(use_case)


# Settings that belong to the application version rather than to an individual rule.
_AI_TUNING = ("prompt", "frames", "span_s", "min_confidence", "required", "recheck_s", "min_interval_s",
              "max_parallel", "windowed")


def apply_current_tuning(use_case: str, definition: RuleDef, mode: str = "live", parallel: int = 4) -> RuleDef:
    """Give a rule created from a preset the wording and AI settings of the version that is running.

    The stored rule is never modified: zones and thresholds stay the user's, while the alert text,
    the question asked to the model and its pacing come from the code. Deploying an earlier version
    therefore brings back exactly its behaviour, and a newer version improves existing rules
    without anyone having to recreate them.

    `mode` is "scan" for an uploaded video and "live" for a camera; `parallel` is how many AI
    requests the installation runs at once.
    """
    if use_case not in PRESETS:
        return definition
    placeholder = {z["role"]: "_" for z in PRESETS[use_case]["zones"]}
    reference = build_preset(use_case, placeholder, {})
    update: dict = {"message": reference.message}
    if definition.vlm is not None and reference.vlm is not None:
        tuning = {k: getattr(reference.vlm, k) for k in _AI_TUNING}
        if use_case == "VOL-01":
            tuning.update(VOL01_PACING[mode])
            if mode == "live":
                tuning["max_parallel"] = max(parallel, 1)
            # no minimum presence any more: a person is examined from the moment they appear
            update["conditions"] = [c.model_copy(update={"value": 0, "op": ">="}) if c.metric == "max_dwell_s" else c
                                    for c in definition.conditions]
        update["vlm"] = definition.vlm.model_copy(update=tuning)
    return definition.model_copy(update=update)


def preset_name(use_case: str, stored_name: str) -> str:
    """Display name of a rule: the current preset name for the six use cases, the stored one otherwise."""
    return PRESETS[use_case]["name"] if use_case in PRESETS else stored_name
