"""Several positive answers about one act become one alert."""
from app.incidents import Incidents, overlap

A = (100.0, 100.0, 200.0, 400.0)          # a person
BESIDE = (215.0, 110.0, 310.0, 400.0)     # someone standing right next to them
FAR = (700.0, 100.0, 800.0, 400.0)        # someone at the other side of the picture


def test_consecutive_clips_of_one_person_are_one_incident_whatever_the_order():
    inc = Incidents()
    new = [inc.add(t, 3.0, 1, A)[1] for t in (9.5, 7.4, 5.3, 15.5, 11.5, 13.5)]     # answers arrive out of order
    assert new == [True, False, False, False, False, False]
    assert len(inc.items) == 1 and inc.items[0]["clips"] == 6
    assert inc.items[0]["start"] == 5.3 - 3.0 and inc.items[0]["end"] == 15.5 and inc.positives == 6


def test_a_new_track_number_at_the_same_place_and_time_joins_the_incident():
    inc = Incidents()
    assert inc.add(35.5, 3.0, 11, A)[1] is True
    assert inc.add(36.9, 3.0, 18, A)[1] is False        # the tracker renumbered the same person
    assert inc.add(40.4, 3.0, 16, BESIDE)[1] is False   # the person beside them, a few seconds later
    assert inc.items[0]["subjects"] == {11, 18, 16}


def test_someone_else_elsewhere_or_later_is_another_incident():
    inc = Incidents()
    inc.add(35.5, 3.0, 11, A)
    assert inc.add(36.0, 3.0, 60, FAR)[1] is True       # same moment, other side of the picture
    assert inc.add(69.3, 3.0, 73, A)[1] is True         # same place, half a minute later, another person
    assert len(inc.items) == 3


def test_the_same_person_long_after_is_a_new_incident():
    inc = Incidents()
    inc.add(10.0, 3.0, 5, A)
    assert inc.add(60.0, 3.0, 5, FAR)[1] is False       # still within two minutes: same incident
    assert inc.add(400.0, 3.0, 5, A)[1] is True


def test_overlap_is_about_people_standing_together():
    assert overlap(A, A) == 1.0
    assert overlap(A, BESIDE) > 0.25 and overlap(A, FAR) == 0.0


def test_walking_means_crossing_the_picture_or_changing_size():
    from app.incidents import is_walking
    stand = [(100, 100, 200, 400), (104, 98, 206, 402), (98, 110, 198, 380)]       # at a shelf: shuffles, bends a little
    cross = [(100, 100, 200, 400), (250, 100, 350, 400), (450, 100, 550, 400)]     # walks across: more than their height
    away = [(100, 100, 220, 460), (120, 120, 210, 380), (140, 140, 200, 330)]      # walks away: shrinks by half
    assert not is_walking(stand) and is_walking(cross) and is_walking(away)
    assert not is_walking([]) and not is_walking([stand[0]])                        # in doubt, the person is examined


def test_an_incident_remembers_whether_someone_standing_still_was_flagged():
    inc = Incidents()
    a, _ = inc.add(10.0, 3.0, 1, A, walking=True)
    assert a["still"] is False                       # only seen while walking: a walker filter would lose it
    inc.add(12.0, 3.0, 1, A, walking=False)
    assert a["still"] is True


def test_a_question_about_the_whole_picture_gives_one_alert_per_event():
    inc = Incidents()                                # "a red car passes": yes at 12, 14 and 16 s, then again at 60 s
    new = [inc.add(t, 2.0, None, None, key=5, quiet_s=10)[1] for t in (14.0, 12.0, 16.0, 60.0)]
    assert new == [True, False, False, True]
    assert inc.add(13.0, 2.0, None, None, key=6, quiet_s=10)[1] is True      # another rule is another matter
