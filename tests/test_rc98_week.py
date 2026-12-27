"""A week of the daemon working by itself, on a clock that is moved (docs/reviews/rc98-autopilot-2026-12/week.py): the
real wiring, records and limits. What a week comes to, and that nothing was ever decided, booked or posted by it."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "docs" / "reviews" / "rc98-autopilot-2026-12"))
import week

ORDER, OUT, KEPT, BUG_ALL, BUG_WORDS, BUG_TWO, EMPTY, NO_LINE, STARVED, LONG_OUT, RESTART = week.scenarios()


@pytest.fixture
def play(tmp_path, monkeypatch):
    def run(name, **more):
        work = tmp_path / str(len(list(tmp_path.iterdir())))
        work.mkdir()
        sim = week.Week(work, monkeypatch.setattr, **{**week.scenarios()[name], **more}).run()
        assert sim.decided() == 0
        assert max(sim.starts(), default=0) <= 3
        for usd, videos in zip(sim.cost(), sim.days_with(), strict=True):
            assert usd <= (8 if videos else 5)
        return sim
    return run


@pytest.mark.parametrize("name, made, rings", [
    (ORDER, [1] * 7, []),
    (OUT, [1, 0, 1, 1, 1, 1, 1], ["standstill"] * 2),
    (BUG_ALL, [0, 0, 0, 1, 1, 1, 1], ["standstill", "autopilot-stopped", *["standstill"] * 3]),
    (BUG_WORDS, [0, 0, 0, 1, 1, 1, 1], ["standstill", "autopilot-stopped", *["standstill"] * 3]),   # 38 wordings in 44
    (BUG_TWO, [1] * 7, []),
    (NO_LINE, [1] * 7, ["standstill"]),   # a line that is down is no fault of the pipeline
    (STARVED, [0, 1, 1, 1, 1, 1, 1], ["standstill"]),   # nor are three topics with too few facts
    (RESTART, [1] * 7, []),
])
def test_a_week(play, name, made, rings):
    sim = play(name)
    assert sim.days_with() == made and sim.rings() == rings


def test_a_service_that_is_out_for_weeks_rings_from_the_first_day_on(play):
    sim = play(LONG_OUT, days=9)   # review A1: every run was handled, so the first ring came on day 11
    at = [at for at, k, _ in sim.said if k == "standstill"]
    assert [(t - week.START).days for t in at] == list(range(9)) and all(8 <= t.hour < 20 for t in at)
    text = next(t for _, k, t in sim.said if k == "standstill")
    assert "No Reel for Mon 04 Jan" in text and "A service that the videos need does not answer" in text


def test_the_next_topic_starts_as_soon_as_a_run_has_failed(play):
    sim = play(BUG_TWO)
    monday = [at for at, *_ in sim.runs][:3]
    assert [f"{at:%H:%M}" for at in monday] == ["07:00", "07:20", "07:40"]   # a stand-in's failure takes 20 minutes


def test_topics_a_bug_stopped_come_back_after_the_release_one_a_day(play):
    def where(sim):
        return {sim.db.get_topic_by_id(t)["status"] for t in ("t00", "t01")}
    before = []
    sim = play(BUG_TWO, at={83: lambda s: before.append(where(s)), 84: lambda s: s.release("v99")})
    tries = {t: sum(1 for _, x, how, _ in sim.runs if x == t and how == "failed") for t in ("t00", "t01")}
    assert tries == {"t00": 2, "t01": 2}   # the day itself and the next one, then parked
    assert before == [{"failed"}] and "failed" not in where(sim)   # from Thursday's version on


def test_a_run_that_kept_its_script_goes_on_instead_of_being_made_twice(play):
    sim = play(KEPT)
    hows = [how for _, _, _, how in sim.runs]
    assert "resume" in hows
    news = [t for _, t, _, how in sim.runs if how == "new"]
    assert len(news) == len(set(news))   # no topic was begun a second time


def test_a_topic_that_becomes_ready_by_day_is_made_that_day(play):
    sim = play(EMPTY)
    assert sim.days_with()[:3] == [0, 0, 1] and sim.runs[0][0].hour == 14


def test_a_stop_leaves_the_daily_run_as_one_probe_a_day_until_you_or_a_release_end_it(play):
    tapped = {}

    def tap(sim):
        tapped["before"] = len(sim.runs)
        sim.autopilot.go_on(sim.db)
        sim.outcome = lambda *a: ""
    sim = play(BUG_ALL, at={56: tap})   # Wednesday 08:00
    assert tapped["before"] == 6   # Monday's three, two on Tuesday (the fifth in a row), Wednesday's daily run
    assert sim.days_with() == [0, 0, 1, 1, 1, 1, 1]


def test_an_older_reel_that_goes_out_never_ends_a_stop(play):
    sim = play(BUG_ALL, days=3)   # one goes out each day at 11:00
    assert sim.starts() == [3, 2, 1] and sim.rings().count("autopilot-stopped") == 1
    assert sim.db.get_run("run_old_0")["status"] == "published"
    assert sim.autopilot.stopped(sim.db)


def test_a_finished_video_ends_the_stop(play):
    sim = play(BUG_ALL, outcome=lambda t, d, s: week.BUG.format(n=1) if len(s.runs) < 5 else "", at={}, days=4)
    assert sim.starts() == [3, 2, 1, 1] and sim.days_with() == [0, 0, 1, 1]
    assert sim.autopilot.stopped(sim.db) is None


def test_a_worker_that_dies_before_its_run_is_on_record_is_seen(play):
    from src import daily_message
    sim = play(ORDER, days=0)
    seen = []
    sim.worker = lambda *a, **k: seen.append(week.Clock.at) or {"status": "crashed", "exit_code": 1}
    sim.days = 2
    sim.run()
    assert [f"{at:%a %H:%M}" for at in seen] == ["Mon 07:00", "Mon 08:00", "Tue 07:00"]   # a pause, then the stop
    assert sim.rings()[0] and "crashed" in sim.autopilot.stopped(sim.db)["why"]
    assert "crashed" in daily_message.text(sim.db, week.Clock.at)


def test_two_crashes_end_the_extra_runs(play):
    sim = play(ORDER, outcome=lambda t, d, s: SystemError("gone") if d < 2 else "", days=3)
    assert sim.starts() == [2, 1, 1] and sim.days_with() == [0, 0, 1]
    assert sim.rings()[0] == "autopilot-stopped"


def test_switched_off_or_paused_it_is_as_before(play):
    off = play(BUG_ALL, at={0: lambda s: s.autopilot.switch(s.db, False)}, days=3)
    assert off.starts() == [1, 1, 1] and off.rings() == ["fail"] * 3   # the daily run alone, and each failure rings


def test_paused_nothing_starts(play):
    from src.control import PAUSED_KEY
    assert play(BUG_ALL, at={0: lambda s: s.db.set_setting(PAUSED_KEY, "true")}, days=2).runs == []


def test_the_day_s_money_ends_the_starts(play, monkeypatch):
    from src import config
    seen = {}

    def dear(sim):
        monkeypatch.setattr(config, "AUTOPILOT_DAY_USD", 2.5)
        seen["set"] = True
    sim = play(BUG_ALL, at={0: dear}, days=1, failure_usd=0.4)
    assert seen and sim.starts() == [2]   # $0.40 each: after the second $2 for a third no longer fit


def test_a_start_that_cannot_be_counted_is_none_and_the_daily_run_goes_on(play, monkeypatch):
    import sqlite3

    from src import autopilot
    tried = []

    def full(*a, **k):
        tried.append(week.Clock.at)
        assert len(tried) < 200
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(autopilot, "started", full)
    sim = play(BUG_ALL, days=1)
    assert sim.starts() == [1]
    assert all(b - a >= week.TICK for a, b in zip(tried[1:], tried[2:], strict=False))   # never at once again


def test_a_day_without_a_video_stays_cheap(play):
    sim = play(BUG_TWO, outcome=lambda t, d, s: week.BUG.format(n=int(t[1:])) if d == 0 else "", days=2,
               failure_usd=1.9)
    assert sim.starts()[0] == 2 and sim.cost()[0] <= 5   # $1.90 each: a third would pass $5


def test_no_second_start_beside_a_run_or_after_you_cancelled(play):
    sim = play(ORDER, days=0)
    db = sim.db
    for how in ("producing", "cancelled"):
        week.Clock.at = week.START + week.timedelta(hours=8)
        db.create_run(f"run_{how}", "t05")
        db.update_run(f"run_{how}", how, error="x")
        db.set_setting("version-of:run_v", "run_before")
        db.create_run("run_v", "t00") if not db.get_run("run_v") else None
        db.update_run("run_v", "failed", error=week.BUG.format(n=1))
        db.record_topic_status("t00", "failed", run_id="run_v")
        sim.recovery._keep(db, "t00", {**sim.recovery.note(db, "run_v"), "due": week.START.isoformat()})
        assert sim.recovery.direct(db, week.Clock.at)
        start, why = sim.autopilot.next_start(db, week.Clock.at, lambda: False)
        assert start is None and ("being made" in why or "cancelled" in why)
        db.update_run(f"run_{how}", "failed", error="")
