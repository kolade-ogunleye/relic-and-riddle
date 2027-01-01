"""A week of the daemon working by itself, on a clock that is moved (docs/reviews/rc98-autopilot-2026-12/week.py): the
real wiring, records and limits. What a week comes to, and that nothing was ever decided, booked or posted by it."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "docs" / "reviews" / "rc98-autopilot-2026-12"))
import week

ORDER, OUT, KEPT, BUG_ALL, BUG_WORDS, BUG_TWO, EMPTY, NO_LINE, STARVED, NO_PICTURE, LONG_OUT, STOCK, IDLE, RESTART = (
    week.scenarios())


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


def test_a_run_whose_pictures_were_missing_goes_on_when_they_arrive_with_the_same_voice(play):
    sim = play(NO_PICTURE)
    mine = [(f"{at:%a}", how, made) for at, t, made, how in sim.runs if t == "t00"]
    assert mine == [("Mon", "new", "failed"), (mine[1][0], "resume", "made")] and mine[1][0] in ("Wed", "Thu")
    assert len({t for _, t, _, how in sim.runs if how == "new"}) == sum(how == "new" for *_, how in sim.runs)
    assert len(sim.voices) == len(set(sim.voices)) == len(sim.runs) - 1    # none for the one that goes on
    assert sim.days_with()[:2] == [1, 1] and sim.rings() == []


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
        sim.autopilot.started(db, week.Clock.at, "daily", f"run_{how}")
        db.set_setting("version-of:run_v", "run_before")
        db.create_run("run_v", "t00") if not db.get_run("run_v") else None
        db.update_run("run_v", "failed", error=week.BUG.format(n=1))
        db.record_topic_status("t00", "failed", run_id="run_v")
        sim.recovery._keep(db, "t00", {**sim.recovery.note(db, "run_v"), "due": week.START.isoformat()})
        assert sim.recovery.direct(db, week.Clock.at)
        start, why = sim.autopilot.next_start(db, week.Clock.at, lambda: False)
        assert start is None and ("being made" in why or "cancelled" in why)
        db.update_run(f"run_{how}", "failed", error="")


# ------------------------------------------------------------------ the stock (src/stock.py)
def test_with_a_stock_of_three_no_day_is_empty_once_it_is_full(play):
    sim = play(STOCK)
    assert sim.out == [1, 2, 3, 4, 5, 6]   # from the first approval on one a day, though one run in three fails
    from src import stock
    assert stock.count(sim.db) == 3 and sim.rings() == []


def test_a_full_stock_that_nobody_decides_on_rings_each_day_from_the_second_on(play):
    sim = play(IDLE)   # review A1: 14 days without a post and no ring
    assert sim.rings() == ["standstill"] * 13 and sim.first_ring() == "Tue, day 2"
    text = next(t for _, k, t in sim.said if k == "standstill")
    assert "3 finished videos wait for your decision" in text and sum(sim.starts()) == 3


def test_reviews_a_check_blocks_and_lost_approvals_are_no_stock(play):
    from src import stock
    sim = play(ORDER, stock=3, days=0)
    db = sim.db
    for n in range(3):
        db.create_run(f"run_{n}", f"t0{n}")
        db.update_run(f"run_{n}", "pending_approval")
        db.record_approval(f"run_{n}", f"t0{n}")
    assert stock.full(db)
    sim.holds.update(run_0="A check blocks this version: Photo credits", run_1=stock.UNREAD)
    db.set_setting(stock.PASSED, '{"run_1": {"ok": false}}')
    assert stock.count(db) == 1 and stock.wanted(db)
    from src.review_evidence import MADE_BEFORE_HOLD
    sim.holds["run_0"] = MADE_BEFORE_HOLD   # after an install: recorded anew within ten minutes
    assert stock.count(db) == 2 and "run_0" in stock.to_renew(db, week.Clock.at)
    assert "run_0" in stock.to_renew(db, week.Clock.at)   # until it has succeeded (round 3, 3c)
    db.update_approval_decision("run_2", "approved")   # its Undo time: still ahead (review B2)
    assert stock.ahead(db)[1] == ["run_2"]
    db.update_run("run_2", "approved")
    assert stock.count(db) == 2
    week.Clock.at += week.timedelta(hours=2)   # and it never got its slot
    assert stock.count(db) == 1
    db.add_scheduled_post("run_2", "reel", (week.Clock.at + week.timedelta(days=1)).isoformat(), [])
    assert stock.count(db) == 2


def test_a_finished_video_that_no_longer_passes_is_no_video_ahead(play):
    """What it needs is on the pinned card (rc99: src/review_state.py, one line); the stock only stops counting it."""
    from src import notifications, stock
    sim = play(ORDER, stock=3, days=0)
    db = sim.db
    for n in range(2):
        db.create_run(f"run_{n}", f"t0{n}")
        db.update_run(f"run_{n}", "pending_approval")
        db.record_approval(f"run_{n}", f"t0{n}")
    stock.look(db)
    assert stock.count(db) == 2
    sim.holds["run_0"] = "A check blocks this version: Facts"
    stock.look(db)
    assert stock.count(db) == 1 and not [i for i in notifications.open_items(db) if "review-blocked" in i["dedupe_key"]]


def test_a_full_stock_rests_and_says_so_and_no_day_is_called_lost(play):
    from src import stock, today
    sim = play(ORDER, stock=3, days=0)
    sim.away = {0, 1, 2}   # you look at nothing for three days
    sim.days = 3
    sim.run()
    assert sim.starts() == [3, 0, 0] and stock.full(sim.db)
    noon = week.START + week.timedelta(days=2, hours=12)
    assert "3 finished videos are ahead" in today.line(sim.db, noon.timestamp())
    assert today.missed_start(sim.db, (noon - week.timedelta(hours=6)).timestamp(), noon.timestamp()) is None


def test_two_rejections_in_a_day_end_its_extra_runs_and_the_daily_run_stays(play):
    sim = play(ORDER, stock=3, days=0)
    real = sim.worker

    def worker(*a, **k):   # you reject each as soon as it is there
        result = real(*a, **k)
        run = result["run_id"]
        sim.db.update_approval_decision(run, "rejected")
        sim.db.update_run(run, "rejected")
        sim.db.record_topic_status(sim.db.get_run(run)["topic_id"], "rejected", run_id=run)
        return result
    sim.worker, sim.days = worker, 4
    sim.run()
    assert sim.starts() == [2, 2, 2, 2] and max(sim.cost()) <= 3.3   # the daily one and one more, never none
    noon = week.START + week.timedelta(days=3, hours=12)
    assert sim.autopilot.next_start(sim.db, noon, lambda: False)[1] == "you rejected 2 videos today"


def test_a_renewal_waits_for_your_words_and_is_tried_again_only_after_a_while(play, monkeypatch):
    from types import SimpleNamespace

    from src import stock
    sim = play(ORDER, stock=3, days=0)
    asked, page = [], {"run": "run_x", "face": "edit"}
    monkeypatch.setattr(stock, "to_renew", lambda db: ["run_x"])
    monkeypatch.setattr(stock, "look", lambda *a: None)
    sim.coord.request_approval = lambda run_id, **k: asked.append(run_id) or {}
    sim.coord.telegram_bot.review = SimpleNamespace(view=lambda: page)
    monkeypatch.setattr(sim.main.threading, "Thread", lambda target, **k: SimpleNamespace(start=target))
    sim.reconcile()
    assert not asked   # your half-written text would be lost
    page["face"] = None
    for minutes in (0, 10, 20, 31):
        week.Clock.at = week.START + week.timedelta(hours=9, minutes=minutes)
        sim.reconcile()
    assert asked == ["run_x", "run_x"]


def test_the_target_is_yours_and_none_is_as_before(play):
    from src import stock
    sim = play(ORDER, days=0)
    assert stock.target(sim.db) == 0 and not stock.full(sim.db) and stock.line(sim.db) == ""
    stock.set_target(sim.db, "3")
    assert stock.target(sim.db) == 3
    stock.set_target(sim.db, "4")   # not one of them
    assert stock.target(sim.db) == 3
    stock.set_target(sim.db, "5")
    assert stock.target(sim.db) == 5
    stock.set_target(sim.db, "3")
    sim.db.set_setting(stock.TARGET, "")
    assert stock.target(sim.db) == 5   # as installed
    sim.autopilot.switch(sim.db, False)
    assert stock.target(sim.db) == 0


def test_what_is_made_next_is_unlike_what_is_ahead(play):
    import json as js
    sim = play(ORDER, stock=3, days=0)
    db = sim.db
    with db._conn() as conn:
        for t in ("t01", "t02", "t03"):
            row = conn.execute("SELECT editorial_json FROM topics WHERE id = ?", (t,)).fetchone()
            conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?", (
                js.dumps({**js.loads(row[0] or "{}"), "sensitivity": ["deaths"]}), t))
    db.create_run("run_x", "t01")
    db.update_run("run_x", "pending_approval")
    db.record_approval("run_x", "t01")
    db.record_topic_status("t01", "in_production", run_id="run_x")
    ranked = [t["id"] for t in db.ranked_topics()]
    assert ranked.index("t06") > ranked.index("t04")   # t06 is of t01's region
    assert ranked[-2:] == ["t02", "t03"] or set(ranked[-2:]) == {"t02", "t03"}   # one sensitive one in three
    db.bump_topic("t02")
    assert db.ranked_topics()[0]["id"] == "t02"   # yours goes first


def test_a_review_is_kept_open_for_two_weeks_before_its_reminder_rings(play):
    from src import config, stock
    sim = play(ORDER, stock=3, days=0)
    db, now = sim.db, week.START + week.timedelta(hours=12)
    for n, (left, old) in enumerate(((80, 1), (200, 1), (80, 15), (-5, 1))):
        week.Clock.at = now - week.timedelta(days=old)
        db.create_run(f"run_{n}", f"t0{n}")
        week.Clock.at = now
        db.update_run(f"run_{n}", "pending_approval")
        db.record_approval(f"run_{n}", f"t0{n}")
        with db._conn() as conn:
            conn.execute("UPDATE approvals SET expires_at = ? WHERE run_id = ?", (
                now.timestamp() + left * 60, f"run_{n}"))
    assert stock.to_renew(db, now) == ["run_0"]
    with db._conn() as conn:   # a documentary's too
        conn.execute("UPDATE runs SET content_format = ? WHERE run_id = 'run_0'", (config.LONG_RUN,))
    assert stock.to_renew(db, now) == ["run_0"]
    stock.set_target(db, "0")
    assert stock.to_renew(db, now) == []


def test_the_daemon_records_such_a_review_anew_and_starts_nothing_for_it(play, monkeypatch):
    from types import SimpleNamespace

    from src import stock
    sim = play(ORDER, stock=3, days=0)
    asked = []
    monkeypatch.setattr(stock, "to_renew", lambda db: asked.append("looked") or ["run_x"])
    monkeypatch.setattr(stock, "full", lambda db: True)
    sim.coord.request_approval = lambda run_id, **k: asked.append((run_id, k["resend"])) or {}
    monkeypatch.setattr(sim.main.threading, "Thread", lambda target, **k: SimpleNamespace(start=target))
    sim.reconcile()
    assert asked == ["looked", ("run_x", True)] and not sim.runs
