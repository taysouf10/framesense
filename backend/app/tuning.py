"""Cost settings that can be changed from the interface, each one a trade the user decides on.

They are off by default: the default behaviour is the one validated on real footage. Each scan
reports what a setting would have saved and lost, so it can be switched on with evidence.
"""
from __future__ import annotations

from .db import get_setting, set_setting

DEFAULTS = {
    "detect_fps": 0,          # GPU scans: 0 = people are looked for on every frame; 10 = ten times per second of video
    "skip_walkers": False,    # True: a person who only walks through the picture is not shown to the model
}


def get_tuning() -> dict:
    stored = get_setting("tuning")
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def set_tuning(values: dict) -> dict:
    current = get_tuning()
    if "detect_fps" in values:
        current["detect_fps"] = 10 if values["detect_fps"] else 0
    if "skip_walkers" in values:
        current["skip_walkers"] = bool(values["skip_walkers"])
    set_setting("tuning", current)
    return current
