"""Rule engine tests: the six POC use cases on synthetic observations."""
from app.rules.engine import ActiveRule, Observation, PersonObs, RuleEngine
from app.rules.presets import PRESETS, build_preset
from app.rules.schema import validate_rule

ZONES = {"cashier": "caissier", "customer": "client", "queue": "file", "shelf": "rayon", "slot": "emplacement"}


def engine_for(use_case: str, **params) -> RuleEngine:
    eng = RuleEngine()
    eng.set_rules([ActiveRule(1, use_case, use_case, build_preset(use_case, ZONES, params))])
    return eng


def vol01(mode, parallel=4):
    """VOL-01 as the pipeline loads it for an uploaded video ("scan") or a camera ("live")."""
    from app.rules.presets import apply_current_tuning
    eng = RuleEngine()
    definition = apply_current_tuning("VOL-01", build_preset("VOL-01", ZONES, {}), mode=mode, parallel=parallel)
    eng.set_rules([ActiveRule(1, "VOL-01", "VOL-01", definition)])
    return eng


def feed(eng, timeline, dt=0.1, answer=lambda c: False):
    """timeline: function t -> list of person ids in the aisle. Returns the clips asked, answered at once."""
    asked = []
    t = 0.0
    while timeline(t) is not None:
        for c in eng.evaluate(Observation(round(t, 3), [PersonObs(i, {"rayon"}) for i in timeline(t)])):
            asked.append(c)
            eng.vlm_result(1, answer(c), c.t, c.subject)
        t += dt
    return asked


def covered(clips, tid):
    """Union of the time ranges examined for one person, as a sorted list of (start, end)."""
    spans = sorted((c.t - c.window_s, c.t) for c in clips if c.subject == tid)
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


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



def test_vol01_requires_ai_and_human_review():
    d = build_preset("VOL-01", ZONES, {})
    assert d.requires_review and d.vlm.required and d.vlm.windowed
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








def test_scene_level_alerts_still_use_the_cooldown():
    eng = engine_for("RAY-01")
    fired = []
    for i in range(0, 1400):
        t = float(i)
        for c in eng.evaluate(Observation(t, [], {"emplacement": 0.6})):
            fired.append(t)
            eng.vlm_result(1, True, t, c.subject)
    assert fired == [60.0, 660.0, 1260.0]          # one alert, then silent for the 600 s cooldown


def test_scan_covers_every_moment_a_person_is_visible():
    # one person visible from 2.0 s to 13.3 s of an uploaded video
    clips = feed(vol01("scan"), lambda t: None if t > 20 else ([1] if 2.0 <= t <= 13.3 else []))
    assert [round(c.t, 1) for c in clips] == [4.0, 6.0, 8.0, 10.0, 12.0, 13.3]   # back to back, then a last clip on leaving
    (start, end), = covered(clips, 1)                                      # one unbroken stretch
    assert start <= 2.0 and abs(end - 13.3) < 0.11
    assert all(c.window_s <= 3.0 for c in clips)


def test_scan_examines_someone_who_is_visible_for_only_a_moment():
    clips = feed(vol01("scan"), lambda t: None if t > 10 else ([7] if 4.0 <= t <= 5.2 else []))
    assert len(clips) == 1 and clips[0].subject == 7 and abs(clips[0].t - 5.2) < 0.11
    assert clips[0].t - clips[0].window_s <= 4.0


def test_scan_never_drops_a_clip_while_the_model_is_busy():
    eng = vol01("scan")
    asked = []
    for i in range(0, 121):                       # 12 s, six people, the model answers nothing meanwhile
        asked += eng.evaluate(Observation(i * 0.1, [PersonObs(k, {"rayon"}) for k in range(6)]))
    assert len(asked) == 36 and eng.skipped() == 0    # 6 people x 6 clips, all handed to the queue


def test_end_of_video_flushes_whoever_is_still_in_view():
    eng = vol01("scan")
    asked = []
    for i in range(0, 46):                        # the video ends at 4.5 s with the person still there
        for c in eng.evaluate(Observation(i * 0.1, [PersonObs(1, {"rayon"})])):
            asked.append(c); eng.vlm_result(1, False, c.t, c.subject)
    asked += eng.flush()
    assert [round(c.t, 1) for c in asked] == [2.0, 4.0, 4.5]
    assert covered(asked, 1) == [(asked[0].t - asked[0].window_s, 4.5)]


def test_live_checks_each_person_every_two_seconds():
    clips = feed(vol01("live"), lambda t: None if t > 20 else [1, 2])
    for tid in (1, 2):
        times = [c.t for c in clips if c.subject == tid]
        gaps = [round(b - a, 1) for a, b in zip(times, times[1:])]
        assert round(times[0], 1) == 2.0 and set(gaps) == {2.0}
        assert all(c.window_s == 3.0 for c in clips if c.subject == tid)


def test_live_skips_instead_of_waiting_when_the_model_is_saturated():
    eng = vol01("live", parallel=2)
    asked = []
    for i in range(0, 101):                       # 10 s, five people, the model never answers
        asked += eng.evaluate(Observation(i * 0.1, [PersonObs(k, {"rayon"}) for k in range(5)]))
    assert len(asked) == 2                         # two requests in flight, the stream goes on


def test_a_flagged_person_is_left_alone_and_the_others_are_still_examined():
    clips = feed(vol01("scan"), lambda t: None if t > 30 else [1, 2], answer=lambda c: c.subject == 1)
    assert [c.subject for c in clips].count(1) == 1
    others = [c.t for c in clips if c.subject == 2]
    assert len(others) >= 14 and max(b - a for a, b in zip(others, others[1:])) <= 2.05


def test_a_new_pass_forgets_who_was_flagged():
    eng = vol01("scan")
    first = feed(eng, lambda t: None if t > 8 else [1], answer=lambda c: True)
    assert len(first) == 1
    eng.reset()
    again = []
    for i in range(0, 60):
        again += eng.evaluate(Observation(i * 0.1, [PersonObs(1, {"rayon"})]))
    assert len(again) == 2                         # examined again, every 2 s


def test_stored_rules_follow_the_running_version_and_are_not_modified():
    from app.rules.presets import apply_current_tuning
    from app.rules.schema import RuleDef

    stored = {   # a VOL-01 rule exactly as version 1 saved it, with its minimum presence of 1 s
        "conditions": [{"metric": "max_dwell_s", "zone": "all screen", "op": ">=", "value": 1}],
        "vlm": {"prompt": "ancienne question", "scope": "person", "frames": 6, "span_s": 4,
                "min_confidence": 0.7, "required": True, "recheck_s": 6},
        "cooldown_s": 60, "severity": "critical", "requires_review": True, "message": "m"}
    before = repr(stored)
    scan = apply_current_tuning("VOL-01", RuleDef.model_validate(stored), mode="scan")
    live = apply_current_tuning("VOL-01", RuleDef.model_validate(stored), mode="live", parallel=3)
    assert scan.vlm.windowed and scan.vlm.recheck_s == 2 and scan.vlm.frames == 8 and "plastic bag" in scan.vlm.prompt
    assert "likely" in scan.vlm.prompt and scan.vlm.min_confidence == 0.5        # every alert is reviewed by a human
    assert live.vlm.windowed and live.vlm.recheck_s == 2 and live.vlm.max_parallel == 3
    assert scan.conditions[0].zone == "all screen" and scan.conditions[0].value == 0     # no minimum presence
    assert scan.message.startswith("Suspicion: product hidden")
    assert repr(stored) == before
    custom = apply_current_tuning("CUSTOM", RuleDef.model_validate(stored), mode="scan")
    assert custom.vlm.prompt == "ancienne question" and custom.vlm.recheck_s == 6 and not custom.vlm.windowed
