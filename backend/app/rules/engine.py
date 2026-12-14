"""Business rules engine: counting, conditions, durations, correlation.

The engine is pure logic. It receives observations stamped with a time `t`
(video time for files, wall clock for live streams) and never looks at the
system clock itself, which makes it deterministic and easy to test.
"""
from __future__ import annotations

import operator
from dataclasses import dataclass, field

from .schema import Condition, RuleDef

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le,
       "==": operator.eq, "!=": operator.ne}
GRACE_S = 1.5   # conditions may flicker off this long without resetting the timer
FLAG_MEMORY_S = 120   # forget an alerted person this long after they were last seen
NEVER = float("-inf")


@dataclass
class PersonObs:
    tid: int
    zones: set[str]
    fallen: bool = False


@dataclass
class Observation:
    t: float
    persons: list[PersonObs]
    zone_diff: dict[str, float | None] = field(default_factory=dict)


@dataclass
class ActiveRule:
    id: int
    name: str
    use_case: str
    definition: RuleDef


@dataclass
class Candidate:
    rule: ActiveRule
    t: float
    held_s: float
    metrics: dict[str, float]
    subject: int | None = None     # track id of the person concerned, when relevant
    needs_vlm: bool = False


@dataclass
class _State:
    since: float | None = None
    false_since: float | None = None
    last_fired: float = NEVER
    vlm_inflight: int = 0
    last_vlm: float = NEVER
    flagged: dict[int, float] = field(default_factory=dict)   # person already alerted -> last time seen
    vlm_checked: dict[int | None, float] = field(default_factory=dict)


class DwellTracker:
    """How long each tracked person has been in each zone."""

    def __init__(self) -> None:
        self.enter: dict[tuple[int, str], float] = {}
        self.seen: dict[tuple[int, str], float] = {}

    def update(self, obs: Observation) -> None:
        for p in obs.persons:
            if p.tid < 0:        # not confirmed by the tracker yet: no stable identity
                continue
            for z in p.zones:
                key = (p.tid, z)
                self.enter.setdefault(key, obs.t)
                self.seen[key] = obs.t
        for key in [k for k, last in self.seen.items() if obs.t - last > GRACE_S]:
            del self.seen[key], self.enter[key]

    def dwell(self, zone: str, t: float) -> dict[int, float]:
        return {tid: t - t0 for (tid, z), t0 in self.enter.items() if z == zone}


class RuleEngine:
    def __init__(self) -> None:
        self.rules: list[ActiveRule] = []
        self.state: dict[int, _State] = {}
        self.dwell = DwellTracker()
        self.last_t: float | None = None

    def set_rules(self, rules: list[ActiveRule]) -> None:
        self.rules = rules
        self.state = {r.id: self.state.get(r.id, _State()) for r in rules}

    def reset(self) -> None:
        """Scene discontinuity (video restart): forget timers and dwell, keep cooldowns."""
        self.dwell = DwellTracker()
        for st in self.state.values():
            st.since = st.false_since = None
            st.vlm_checked.clear()
            st.flagged.clear()          # track ids start again from 1

    # ------------------------------------------------------------ metrics

    def _measure(self, c: Condition, obs: Observation) -> tuple[float | None, list[int]]:
        """Value of the metric, and the track ids that make the condition true."""
        if c.metric == "count":
            return float(sum(1 for p in obs.persons if c.zone is None or c.zone in p.zones)), []
        if c.metric == "fallen_count":
            tids = [p.tid for p in obs.persons if p.fallen and (c.zone is None or c.zone in p.zones)]
            return float(len(tids)), tids
        if c.metric == "max_dwell_s":
            dwell = self.dwell.dwell(c.zone or "", obs.t)
            tids = [tid for tid, d in dwell.items() if OPS[c.op](d, c.value)]
            return max(dwell.values(), default=0.0), tids
        if c.metric == "zone_diff":
            return obs.zone_diff.get(c.zone or ""), []
        return None, []

    def _check(self, d: RuleDef, obs: Observation) -> tuple[bool, dict[str, float], list[int]]:
        ok, metrics, subjects = True, {}, []
        for c in d.conditions:
            value, tids = self._measure(c, obs)
            key = f"{c.metric}({c.zone})" if c.zone else c.metric
            if value is None:
                ok = False
                continue
            metrics[key] = round(value, 2)
            ok = ok and OPS[c.op](value, c.value)
            subjects.extend(tids)
        return ok, metrics, subjects

    # ------------------------------------------------------------ evaluation

    def evaluate(self, obs: Observation) -> list[Candidate]:
        if self.last_t is not None and obs.t < self.last_t:
            self.reset()
        self.last_t = obs.t
        self.dwell.update(obs)
        out: list[Candidate] = []
        for rule in self.rules:
            d, st = rule.definition, self.state[rule.id]
            ok, metrics, subjects = self._check(d, obs)
            if not ok:
                if st.since is not None:
                    if st.false_since is None:
                        st.false_since = obs.t
                    if obs.t - st.false_since > GRACE_S:
                        st.since = st.false_since = None
                continue
            st.false_since = None
            if st.since is None:
                st.since = obs.t
            held = obs.t - st.since
            if held < d.duration_s or obs.t - st.last_fired < d.cooldown_s:
                continue
            subject = None
            if d.vlm:
                if st.vlm_inflight >= d.vlm.max_parallel or obs.t - st.last_vlm < d.vlm.min_interval_s:
                    continue
                # ask about the person/scene checked least recently, at most every recheck_s
                # A person who already triggered an alert is left alone; everyone else is examined.
                for p in obs.persons:
                    if p.tid in st.flagged:
                        st.flagged[p.tid] = obs.t
                for tid in [k for k, seen in st.flagged.items() if obs.t - seen > FLAG_MEMORY_S]:
                    del st.flagged[tid]
                candidates = [s for s in dict.fromkeys(subjects) if s not in st.flagged]
                if subjects and not candidates:
                    continue
                pool: list[int | None] = candidates or [None]
                pool.sort(key=lambda s: st.vlm_checked.get(s, NEVER))
                subject = pool[0]
                if obs.t - st.vlm_checked.get(subject, NEVER) < d.vlm.recheck_s:
                    continue
                st.vlm_inflight += 1
                st.last_vlm = obs.t
                st.vlm_checked[subject] = obs.t
            else:
                subject = subjects[0] if subjects else None
                st.last_fired = obs.t
            out.append(Candidate(rule, obs.t, round(held, 1), metrics, subject, needs_vlm=bool(d.vlm)))
        return out

    def vlm_result(self, rule_id: int, fired: bool, t: float, subject: int | None = None) -> None:
        """Called when the contextual analysis of a candidate has finished.

        An alert about an identified person silences that person only. An alert about the scene
        (or about someone the tracker has not confirmed) starts the rule's cooldown instead.
        """
        st = self.state.get(rule_id)
        if st:
            st.vlm_inflight = max(st.vlm_inflight - 1, 0)
            if fired and subject is not None and subject >= 0:
                st.flagged[subject] = t
            elif fired:
                st.last_fired = t
