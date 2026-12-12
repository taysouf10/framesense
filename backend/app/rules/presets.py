"""Ready-made rules for the six POC use cases."""
from __future__ import annotations

from .schema import Condition, RuleDef, VlmStep

PRESETS: dict[str, dict] = {
    "CAI-01": {
        "name": "Caisse ouverte sans caissier",
        "domain": "Caisses",
        "description": "Un client attend devant une caisse ouverte alors qu'aucun caissier n'est à son poste.",
        "zones": [
            {"role": "cashier", "label": "Poste du caissier", "anchor": "center"},
            {"role": "customer", "label": "Zone client devant la caisse", "anchor": "feet"},
        ],
        "params": {"duration_s": 30},
    },
    "CAI-02": {
        "name": "Saturation d'une file d'attente",
        "domain": "Caisses",
        "description": "Trop de clients dans la file pendant une durée continue.",
        "zones": [{"role": "queue", "label": "File d'attente", "anchor": "feet"}],
        "params": {"max_people": 5, "duration_s": 20},
    },
    "CAI-03": {
        "name": "Temps d'attente excessif",
        "domain": "Caisses",
        "description": "Un client reste dans la file plus longtemps que le seuil.",
        "zones": [{"role": "queue", "label": "File d'attente", "anchor": "feet"}],
        "params": {"max_wait_s": 300},
    },
    "VOL-01": {
        "name": "Produit placé dans une poche ou un sac personnel",
        "domain": "Suspicion de vol",
        "description": "Analyse multimodale d'une personne présente devant un rayon. Vérification humaine obligatoire.",
        "zones": [{"role": "shelf", "label": "Allée devant le rayon", "anchor": "feet"}],
        "params": {"min_presence_s": 4},
    },
    "SEC-01": {
        "name": "Chute d'une personne",
        "domain": "Sécurité",
        "description": "Posture de chute détectée, confirmée par l'IA multimodale si elle est disponible.",
        "zones": [],
        "params": {"duration_s": 2},
    },
    "RAY-01": {
        "name": "Emplacement produit vide",
        "domain": "Rayons",
        "description": "L'emplacement diffère durablement de son image de référence (rayon plein).",
        "zones": [{"role": "slot", "label": "Emplacement produit", "anchor": "center"}],
        "params": {"min_change": 0.3, "duration_s": 60},
    },
}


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
            message="Client devant une caisse ouverte sans caissier.")
    if use_case == "CAI-02":
        return RuleDef(
            conditions=[Condition(metric="count", zone=z("queue"), op=">", value=p["max_people"])],
            duration_s=p["duration_s"], cooldown_s=120, severity="warning",
            message=f"File d'attente saturée : plus de {int(p['max_people'])} clients.")
    if use_case == "CAI-03":
        return RuleDef(
            conditions=[Condition(metric="max_dwell_s", zone=z("queue"), op=">", value=p["max_wait_s"])],
            cooldown_s=300, severity="warning",
            message=f"Temps d'attente supérieur à {int(p['max_wait_s'] // 60)} min dans la file.")
    if use_case == "VOL-01":
        return RuleDef(
            conditions=[Condition(metric="max_dwell_s", zone=z("shelf"), op=">=", value=p["min_presence_s"])],
            vlm=VlmStep(
                prompt=("Ces images successives montrent une personne dans un rayon de magasin. "
                        "La personne place-t-elle un produit du rayon dans une poche de ses vêtements "
                        "ou dans un sac qu'elle porte ou qu'elle a apporté (sac à main, sac à dos, sac en plastique, "
                        "sachet, cabas), et non dans un panier ou un chariot du magasin ? "
                        "Réponds detected=true uniquement si le geste est clairement visible."),
                # Version 2: each person is re-examined every 3 s (was 6 s) with overlapping 4 s windows,
                # and two requests may run at once so the pace does not depend on the model's latency.
                scope="person", frames=6, span_s=4, min_confidence=0.7, required=True,
                recheck_s=3, min_interval_s=1.5, max_parallel=2),
            cooldown_s=60, severity="critical", requires_review=True,
            message="Suspicion : produit placé dans une poche ou un sac personnel. À vérifier par un opérateur.")
    if use_case == "SEC-01":
        return RuleDef(
            conditions=[Condition(metric="fallen_count", op=">=", value=1)],
            duration_s=p["duration_s"],
            vlm=VlmStep(
                prompt=("Une personne est-elle tombée ou allongée au sol sur ces images ? "
                        "Réponds detected=false si elle est seulement penchée, accroupie ou assise."),
                scope="person", frames=3, span_s=2, min_confidence=0.6, required=False, recheck_s=5),
            cooldown_s=60, severity="critical",
            message="Chute d'une personne détectée.")
    if use_case == "RAY-01":
        return RuleDef(
            conditions=[Condition(metric="zone_diff", zone=z("slot"), op=">", value=p["min_change"])],
            duration_s=p["duration_s"],
            vlm=VlmStep(
                prompt=("Cette image montre un emplacement de rayon. L'emplacement est-il vide "
                        "(plus aucun produit, fond ou étagère visible) ?"),
                scope="zone", zone=z("slot"), frames=1, min_confidence=0.6, required=False, recheck_s=30),
            cooldown_s=600, severity="info",
            message="Emplacement produit vide.")
    raise KeyError(use_case)


# AI settings that belong to the application version rather than to an individual rule.
_AI_TUNING = ("prompt", "frames", "span_s", "min_confidence", "required", "recheck_s", "min_interval_s", "max_parallel")


def apply_current_tuning(use_case: str, definition: RuleDef) -> RuleDef:
    """Give a rule created from a preset the AI settings of the version that is running.

    The stored rule is never modified: zones and thresholds stay the user's, while the question
    asked to the model and its pacing come from the code. Deploying an earlier version therefore
    brings back exactly its behaviour, and a newer version improves existing rules without
    anyone having to recreate them.
    """
    if use_case not in PRESETS or definition.vlm is None:
        return definition
    placeholder = {z["role"]: "_" for z in PRESETS[use_case]["zones"]}
    reference = build_preset(use_case, placeholder, {}).vlm
    if reference is None:
        return definition
    vlm = definition.vlm.model_copy(update={k: getattr(reference, k) for k in _AI_TUNING})
    return definition.model_copy(update={"vlm": vlm})
