"""A week of the daemon working by itself, on a clock that is moved (docs/reviews/rc98-autopilot-2026-12/week.py): the
real wiring, records and limits. What a week comes to, and that nothing was ever decided, booked or posted by it."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "docs" / "reviews" / "rc98-autopilot-2026-12"))
import week

ORDER, OUT, KEPT, BUG_ALL, BUG_TWO, EMPTY, RESTART = list(week.scenarios())[:7]


@pytest.fixture
def play(tmp_path, monkeypatch):
    def run(name, **more):
        sim = week.Week(tmp_path, monkeypatch.setattr, **{**week.scenarios()[name], **more}).run()
        assert sim.decided() == 0
        assert max(sim.starts()) <= 3
        return sim
    return run


@pytest.mark.parametrize("name, made, rings", [
    (ORDER, [1] * 7, []),
    (OUT, [1, 0, 1, 1, 1, 1, 1], []),
    (BUG_ALL, [0, 0, 0, 1, 1, 1, 1], ["autopilot-stopped"]),
    (BUG_TWO, [1] * 7, []),
    (RESTART, [1] * 7, []),
])
def test_a_week(play, name, made, rings):
    sim = play(name)
    assert sim.days_with() == made and sim.rings() == rings


def test_the_next_topic_starts_as_soon_as_a_run_has_failed(play):
    sim = play(BUG_TWO)
    monday = [at for at, *_ in sim.runs][:3]
    assert [f"{at:%H:%M}" for at in monday] == ["07:00", "07:20", "07:40"]   # a stand-in's failure takes 20 minutes


def test_topics_a_bug_stopped_come_back_after_the_release_one_a_day(play):
    sim = play(BUG_TWO)
    back = {t: next(at for at, x, how, _ in sim.runs if x == t and how == "made") for t in ("t00", "t01")}
    tries = {t: sum(1 for _, x, how, _ in sim.runs if x == t and how == "failed") for t in back}
    assert tries == {"t00": 2, "t01": 2}   # the day itself and the next one, then parked
    days = {(at - week.START).days for at in back.values()}
    assert len(days) == 2 and min(days) >= 3   # Thursday's version


def test_a_run_that_kept_its_script_goes_on_instead_of_being_made_twice(play):
    sim = play(KEPT)
    hows = [how for _, _, _, how in sim.runs]
    assert "resume" in hows
    news = [t for _, t, _, how in sim.runs if how == "new"]
    assert len(news) == len(set(news))   # no topic was begun a second time


def test_a_topic_that_becomes_ready_by_day_is_made_that_day(play):
    sim = play(EMPTY)
    assert sim.days_with()[:3] == [0, 0, 1] and sim.runs[0][0].hour == 14


def test_a_stop_holds_the_daily_run_too_until_you_or_a_release_start_it(play):
    tapped = {}

    def tap(sim):
        tapped["before"] = len(sim.runs)
        sim.autopilot.go_on(sim.db)
        sim.outcome = lambda *a: ""
    sim = play(BUG_ALL, at={56: tap})   # Wednesday 08:00
    assert tapped["before"] == 3   # Monday's three; none on Tuesday or on Wednesday at 07:00
    assert sim.days_with() == [0, 0, 1, 1, 1, 1, 1]


def test_two_crashes_stop_the_runs(play):
    sim = play(ORDER, outcome=lambda t, d, s: SystemError("gone") if d < 2 else "", days=3)
    assert sim.starts()[:2] == [2, 0] and sim.rings() == ["autopilot-stopped"]


def test_switched_off_or_paused_it_is_as_before(play):
    off = play(BUG_ALL, at={0: lambda s: s.autopilot.switch(s.db, False)}, days=3)
    assert off.starts() == [1, 1, 1] and off.rings() == []   # the daily run alone, as before


def test_paused_nothing_starts(play):
    from src.control import PAUSED_KEY
    assert play(BUG_ALL, at={0: lambda s: s.db.set_setting(PAUSED_KEY, "true")}, days=2).runs == []


def test_the_day_s_money_ends_the_starts(play, monkeypatch):
    from src import config
    seen = {}

    def dear(sim):
        monkeypatch.setattr(config, "AUTOPILOT_DAY_USD", 2.5)
        seen["set"] = True
    sim = play(BUG_ALL, at={0: dear}, days=1)
    assert seen and sim.starts() == [2]   # $0.40 each: after the second $2 for a third no longer fit
