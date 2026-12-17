"""One theft, one alert.

The model is asked about each person every two seconds, several questions at a time, so one act is
usually flagged more than once: by consecutive clips of the same person, by a clip of the person
standing next to them, or again after the tracker lost the person for a moment and gave them a new
number. Positive answers that belong together are grouped into one incident; only the first one
raises an alert.
"""
from __future__ import annotations

import threading

SAME_PERSON_S = 120.0      # the same tracked person within this long is the same incident
NEAR_S = 6.0               # two different track numbers: clips ending within this long of each other...
OVERLAP = 0.25             # ...whose (enlarged) boxes overlap at least this much are the same scene
KEEP_MARKS = 12


def _grow(box: tuple, x: float = 0.3, y: float = 0.1) -> tuple:
    w, h = box[2] - box[0], box[3] - box[1]
    return box[0] - w * x, box[1] - h * y, box[2] + w * x, box[3] + h * y


def overlap(a: tuple, b: tuple) -> float:
    """Shared area of two boxes, each enlarged like the picture shown to the model, over the smaller one."""
    a, b = _grow(a), _grow(b)
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / smaller if smaller > 0 else 0.0


class Incidents:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.items: list[dict] = []
        self.positives = 0

    def add(self, t: float, window_s: float, subject: int | None, box: tuple | None) -> tuple[dict, bool]:
        """Record a positive answer about `subject` for the clip ending at `t`.

        Returns (incident, True) when it starts a new incident, (incident, False) when it joins one.
        Answers can arrive in any order.
        """
        start = t - max(window_s, 0.0)
        with self._lock:
            self.positives += 1
            for inc in self.items:
                same_person = (subject is not None and subject in inc["subjects"]
                               and start <= inc["end"] + SAME_PERSON_S and t >= inc["start"] - SAME_PERSON_S)
                same_scene = box is not None and any(
                    abs(t - mark_t) <= NEAR_S and overlap(box, mark_box) >= OVERLAP
                    for mark_t, mark_box in inc["marks"])
                if same_person or same_scene:
                    inc["start"], inc["end"] = min(inc["start"], start), max(inc["end"], t)
                    inc["clips"] += 1
                    if subject is not None:
                        inc["subjects"].add(subject)
                    if box is not None and len(inc["marks"]) < KEEP_MARKS:
                        inc["marks"].append((t, box))
                    return inc, False
            inc = {"start": start, "end": t, "clips": 1, "alert_id": None,
                   "subjects": set() if subject is None else {subject},
                   "marks": [] if box is None else [(t, box)]}
            self.items.append(inc)
            return inc, True
