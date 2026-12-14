"""Rule engine tests: the six POC use cases on synthetic observations."""
from app.rules.engine import ActiveRule, Observation, PersonObs, RuleEngine
from app.rules.presets import PRESETS, build_preset
from app.rules.schema import validate_rule

ZONES = {"cashier": "caissier", "customer": "client", "queue": "file", "shelf": "rayon", "slot": "emplacement"}


def engine_for(use_case: str, **params) -> RuleEngine:
    eng = RuleEngine()
    eng.set_rules([ActiveRule(1, use_case, use_case, build_preset(use_case, ZONES, params))])
    return eng


def run(eng, frames, dt=0.5):
    """frames: list of (persons, zone_diff). Returns [(t, candidate), ...]."""
    out = []
    for i, (persons, diff) in enumerate(frames):
        t = i * dt
        out += [(t, c) for c in eng.evaluate(Observation(t, persons, diff))]
    return out


def people(n, zone, start=1):
    return [PersonObs(start + i, {zone}) for i in range(n)]


def test_cai01_customer_without_cashier_after_30s():
    eng = engine_for("CAI-01")
    waiting = (people(1, "client"), {})
    fired = run(eng, [waiting] * 70)
    assert [t for t, _ in fired] == [30.0]            # once, then cooldown


def test_cai01_no_alert_when_cashier_present():
    eng = engine_for("CAI-01")
    frame = (people(1, "client") + [PersonObs(9, {"caissier"})], {})
    assert run(eng, [frame] * 100) == []


def test_cai02_queue_above_5_for_20s():
    eng = engine_for("CAI-02")
    fired = run(eng, [(people(5, "file"), {})] * 60)
    assert fired == []                                 # exactly 5 is not "more than 5"
    eng = engine_for("CAI-02")
    fired = run(eng, [(people(6, "file"), {})] * 60)
    assert fired[0][0] == 20.0 and fired[0][1].metrics["count(file)"] == 6


def test_cai02_short_peak_does_not_alert_and_flicker_is_tolerated():
    eng = engine_for("CAI-02")
    frames = [(people(6, "file"), {})] * 20 + [(people(3, "file"), {})] * 10 + [(people(6, "file"), {})] * 20
    assert run(eng, frames) == []                      # 10 s, gap of 5 s, 10 s
    eng = engine_for("CAI-02")
    frames = [(people(6, "file"), {})] * 20 + [(people(5, "file"), {})] * 2 + [(people(6, "file"), {})] * 30
    assert run(eng, frames)[0][0] == 20.0              # one-second detection miss keeps the timer


def test_cai03_wait_over_threshold_identifies_the_person():
    eng = engine_for("CAI-03", max_wait_s=60)
    frames = [([PersonObs(7, {"file"})] + ([PersonObs(8, {"file"})] if i > 100 else []), {}) for i in range(140)]
    fired = run(eng, frames)
    assert len(fired) == 1 and fired[0][0] == 60.5 and fired[0][1].subject == 7


def test_cai03_leaving_the_queue_resets_the_wait():
    eng = engine_for("CAI-03", max_wait_s=60)
    frames = [(people(1, "file"), {})] * 100 + [([], {})] * 10 + [(people(1, "file"), {})] * 100
    assert run(eng, frames) == []


def test_sec01_fall_needs_two_seconds_and_asks_the_ai():
    eng = engine_for("SEC-01")
    fallen = ([PersonObs(3, set(), fallen=True)], {})
    upright = ([PersonObs(3, set())], {})
    assert run(eng, [fallen] * 3 + [upright] * 10) == []
    eng = engine_for("SEC-01")
    fired = run(eng, [fallen] * 10)
    assert len(fired) == 1 and fired[0][0] == 2.0      # pending AI answer: no second request
    assert fired[0][1].needs_vlm and fired[0][1].subject == 3


def test_vol01_negative_ai_answer_is_rechecked_then_positive_fires_once():
    eng = engine_for("VOL-01")
    frame = (people(1, "rayon"), {})
    obs = lambda t: Observation(t, *frame)  # noqa: E731
    cands = [c for t in range(0, 5) for c in eng.evaluate(obs(t))]
    assert len(cands) == 1 and cands[0].t == 4 and cands[0].needs_vlm
    assert eng.evaluate(obs(5)) == []                  # analysis still running
    eng.vlm_result(1, False, 4)
    assert eng.evaluate(obs(6)) == []                  # recheck_s = 3 not elapsed
    again = eng.evaluate(obs(10))
    assert len(again) == 1
    eng.vlm_result(1, True, 10, again[0].subject)
    assert all(eng.evaluate(obs(t)) == [] for t in range(11, 200))  # an alerted person is not examined again


def test_vol01_requires_ai_and_human_review():
    d = build_preset("VOL-01", ZONES, {})
    assert d.requires_review and d.vlm.required
    zones = [{"name": "rayon"}]
    assert not validate_rule(d, zones, ai_configured=False)["valid"]
    assert validate_rule(d, zones, ai_configured=True)["valid"]


def test_ray01_empty_slot_after_60s_and_missing_reference_never_fires():
    eng = engine_for("RAY-01")
    fired = run(eng, [([], {"emplacement": 0.6})] * 130)
    assert [t for t, _ in fired] == [60.0]
    eng = engine_for("RAY-01")
    assert run(eng, [([], {"emplacement": None})] * 200) == []
    eng = engine_for("RAY-01")
    assert run(eng, [([], {"emplacement": 0.1})] * 200) == []


def test_video_restart_resets_timers():
    eng = engine_for("CAI-02")
    frame = (people(6, "file"), {})
    for t in range(0, 15):
        assert eng.evaluate(Observation(t, *frame)) == []
    assert eng.evaluate(Observation(0, *frame)) == []  # time went backwards
    assert eng.evaluate(Observation(15, *frame)) == []


def test_validation_reports_unknown_zone():
    d = build_preset("CAI-02", ZONES, {})
    result = validate_rule(d, [{"name": "autre"}], ai_configured=False)
    assert not result["valid"] and "file" in result["errors"][0]


def test_all_presets_build():
    for use_case in PRESETS:
        assert build_preset(use_case, ZONES, {}).conditions


def test_unconfirmed_people_count_but_have_no_dwell_time():
    eng = engine_for("CAI-02", max_people=1, duration_s=2)
    frame = ([PersonObs(-1, {"file"}), PersonObs(-2, {"file"})], {})
    assert run(eng, [frame] * 10)[0][0] == 2.0
    eng = engine_for("CAI-03", max_wait_s=5)
    assert run(eng, [([PersonObs(-1, {"file"})], {})] * 60) == []


def test_ai_requests_are_spaced_even_when_people_keep_changing():
    eng = engine_for("VOL-01", min_presence_s=1)
    asked = []
    for i in range(0, 40):                       # a new track id every half second, as with unstable tracking
        t = i * 0.5
        persons = [PersonObs(100 + i // 3, {"rayon"}), PersonObs(200 + i // 3, {"rayon"})]
        for c in eng.evaluate(Observation(t, persons)):
            asked.append(t)
            eng.vlm_result(1, False, t)
    gaps = [b - a for a, b in zip(asked, asked[1:])]
    assert asked and min(gaps) >= 1.5


def test_vol01_v2_examines_each_person_every_three_seconds():
    eng = engine_for("VOL-01", min_presence_s=1)
    asked = {7: [], 8: []}
    for i in range(0, 61):                       # two people stay 30 s in the aisle
        t = i * 0.5
        for c in eng.evaluate(Observation(t, [PersonObs(7, {"rayon"}), PersonObs(8, {"rayon"})])):
            asked[c.subject].append(t)
            eng.vlm_result(1, False, t)
    for times in asked.values():
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert len(times) >= 9 and max(gaps) <= 3.5     # windows of 4 s overlap: no moment is skipped


def test_two_ai_requests_may_run_at_once_but_not_three():
    eng = engine_for("VOL-01", min_presence_s=1)
    people_in_aisle = [PersonObs(i, {"rayon"}) for i in (1, 2, 3)]
    started = []
    for i in range(0, 20):                       # the model never answers during these 10 s
        started += eng.evaluate(Observation(i * 0.5, people_in_aisle))
    assert len(started) == 2


def test_preset_rules_follow_the_running_version_without_touching_stored_data():
    from app.rules.presets import apply_current_tuning
    from app.rules.schema import RuleDef

    stored = {   # a VOL-01 rule exactly as version 1 saved it
        "conditions": [{"metric": "max_dwell_s", "zone": "all screen", "op": ">=", "value": 1}],
        "vlm": {"prompt": "ancienne question", "scope": "person", "frames": 6, "span_s": 4,
                "min_confidence": 0.7, "required": True, "recheck_s": 6},
        "cooldown_s": 60, "severity": "critical", "requires_review": True, "message": "m"}
    before = repr(stored)
    live = apply_current_tuning("VOL-01", RuleDef.model_validate(stored))
    assert live.vlm.recheck_s == 3 and live.vlm.max_parallel == 2 and "plastic bag" in live.vlm.prompt
    assert live.message.startswith("Suspicion: product placed")
    assert live.conditions[0].zone == "all screen" and live.conditions[0].value == 1
    assert repr(stored) == before
    custom = apply_current_tuning("CUSTOM", RuleDef.model_validate(stored))
    assert custom.vlm.prompt == "ancienne question" and custom.vlm.recheck_s == 6


def test_after_an_alert_everyone_else_keeps_being_examined_without_any_pause():
    eng = engine_for("VOL-01", min_presence_s=1)
    thief, shopper = PersonObs(1, {"rayon"}), PersonObs(2, {"rayon"})
    asked = []
    for i in range(0, 241):                      # two minutes at 2 observations per second
        t = i * 0.5
        present = [thief, shopper] if t >= 5 else [thief]     # the second person arrives after 5 s
        for c in eng.evaluate(Observation(t, present)):
            asked.append((t, c.subject))
            eng.vlm_result(1, c.subject == 1, t, c.subject)    # the model says yes for person 1 only
    assert [s for _, s in asked].count(1) == 1                 # flagged once, never examined again
    others = [t for t, s in asked if s == 2]
    gaps = [b - a for a, b in zip(others, others[1:])]
    assert others[0] <= 6.5 and max(gaps) <= 3.5               # no 60-second blind spot after the alert
    assert len(others) >= 35


def test_a_new_video_pass_forgets_who_was_flagged():
    eng = engine_for("VOL-01", min_presence_s=1)
    for t in (0, 1, 2):
        for c in eng.evaluate(Observation(t, people(1, "rayon"))):
            eng.vlm_result(1, True, t, c.subject)
    assert all(eng.evaluate(Observation(t, people(1, "rayon"))) == [] for t in range(3, 30))
    eng.reset()                                   # the video starts again: track ids restart from 1
    assert any(eng.evaluate(Observation(t, people(1, "rayon"))) for t in range(30, 35))


def test_scene_level_alerts_still_use_the_cooldown():
    eng = engine_for("RAY-01")
    fired = []
    for i in range(0, 1400):
        t = float(i)
        for c in eng.evaluate(Observation(t, [], {"emplacement": 0.6})):
            fired.append(t)
            eng.vlm_result(1, True, t, c.subject)
    assert fired == [60.0, 660.0, 1260.0]          # one alert, then silent for the 600 s cooldown
