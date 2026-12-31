"""One or two Reels a day (rc92, src/cadence.py), on the real booking code and a frozen clock
(docs/reviews/rc92-cadence-2026-12-25/simulate.py): which topics are ready, the video, the decision and every upload are
stand-ins. No network."""
import json
import sys
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import pytest
import test_daemon_wiring as wiring

import main
from src import cadence, config, control, post_schedule as ps, publishable, topic_policy
from src.fb_text_post import feed_day_taken

sys.path.insert(0, str(Path(__file__).parents[1] / "docs" / "reviews" / "rc92-cadence-2026-12-25"))
import simulate
from simulate import ABT, ET, START, Clock, Sim

DAY = START.date()
daemon_env = wiring.daemon_env   # its fixture


def at(hour, minute=0, day=0):
    """The operator's time (ABT) `day` days on; the slots are 12:00 and 19:00 ET, 11:00 and 18:00 ABT."""
    return datetime.combine(DAY + timedelta(days=day), time(hour, minute), ABT)


def et(hour, minute=0, day=0):
    return datetime.combine(DAY + timedelta(days=day), time(hour, minute), ET)


@pytest.fixture
def sim(tmp_path, monkeypatch):
    s = Sim(tmp_path / "sim", monkeypatch.setattr, ready=20, sensitive=0)
    yield s
    s.close()


def _two(s, on=True):
    s.db.set_setting(cadence.STATE, json.dumps({"two": on, "allowed": 2}))


def _first(s, hour=7, topic="t00"):
    """The day's first episode, made and under review by an hour later."""
    Clock.at = at(hour)
    s.start(topic, 1)
    Clock.at = at(hour + 1)
    s.decide = lambda day, n: (99, "approve")
    s.step()
    return s.runs[-1]


def _second(s):
    chosen = cadence.plan_second(s.db, s._say, s.quota)
    cadence.claim(s.db, chosen)
    s.start(chosen["topic"], 2)
    Clock.at += timedelta(hours=1)
    s.step()
    return s.runs[-1]


def _approve(s, run):
    s.db.update_approval_decision(run["run"], "approved", decided_by="you")
    return datetime.fromisoformat(s.coord.schedule_run(run["run"])["scheduled_for"])


# ------------------------------------------------------------------------------------------------ one or two

def test_two_a_day_starts_at_14_ready_topics_and_ends_under_7_each_said_once(sim):
    seen = []
    for ready in (0, 13, 14, 20, 13, 7, 6, 0, 13, 14):
        sim.pool = {f"t{i:02d}" for i in range(ready)}
        cadence.check(sim.db, sim._say)
        seen.append(cadence.two(sim.db))
    assert seen == [False, False, True, True, True, True, False, False, False, True]
    said = [t for _, key, t in sim.said if key == "reels-per-day"]
    assert ["Two Reels" in t for t in said] == [True, False, True]
    assert "6 topics are ready" in said[1] and "Booked Reels keep their times" in said[1]


def test_your_switch_holds_one_a_day_and_nothing_else(sim):
    _two(sim)
    handler = control.make_command_handler(sim.db, lambda: None, lambda *a: "")
    text, buttons = handler("v2.reelset", "1")
    assert not cadence.two(sim.db) and "you allow one." in text
    cadence.check(sim.db, sim._say)
    assert not cadence.two(sim.db) and not sim.said
    text, _ = handler("v2.reelset", "2")
    assert "up to two" in text and not cadence.two(sim.db)   # the next nightly count starts it
    cadence.check(sim.db, sim._say)
    assert cadence.two(sim.db)
    handler("v2.reelset", "3")   # not one of the two: nothing changes
    assert cadence.two(sim.db)
    from src.telegram_commands import normalise_command
    assert normalise_command("posts", "reels 1") == ("v2.reelset", "1")
    assert normalise_command("posts", "reels") == ("v2.reels", "")
    assert "v2.reels:" in str(handler("cslots", "")[1])


def test_up_to_two_tapped_while_two_a_day_is_on_changes_nothing(sim):
    cadence.check(sim.db, sim._say)
    sim.pool = {f"t{i:02d}" for i in range(10)}   # enough to go on, too few to begin
    handler = control.make_command_handler(sim.db, lambda: None, lambda *a: "")
    text, _ = handler("v2.reelset", "2")
    assert cadence.two(sim.db) and "Now: <b>two</b>" in text
    cadence.check(sim.db, sim._say)
    assert cadence.two(sim.db) and len(sim.said) == 1


def test_posting_times_too_close_for_two_reels_keep_one_a_day(sim, monkeypatch):
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "13:00"])
    cadence.check(sim.db, sim._say)
    assert not cadence.two(sim.db) and ps.day_slots(DAY) == [ps.reel_time(DAY)]


def test_a_night_whose_picture_records_cannot_be_read_does_not_end_two_a_day(sim, monkeypatch):
    from src import topic_intake
    cadence.check(sim.db, sim._say)
    monkeypatch.setattr(topic_intake, "state", lambda t: topic_intake.Intake(topic_intake.UNREADABLE))
    cadence.check(sim.db, sim._say)
    assert cadence.two(sim.db) and len(sim.said) == 1
    _two(sim, False)
    cadence.check(sim.db, sim._say)
    assert not cadence.two(sim.db)            # nor does it begin on what nobody could read


def test_the_release_starts_at_one_a_day_and_two_come_only_by_your_switch(sim):
    """Operator, 25 December: one Reel a day at first; two stay available on Slots."""
    sim.db.set_setting(cadence.STATE, "{}")      # as installed: nobody touched the switch
    cadence.check(sim.db, sim._say)
    assert not cadence.two(sim.db) and not sim.said
    text, rows = cadence.screen(sim.db)
    assert "you allow one." in text and rows[0][0]["text"] == "✅ One a day"
    cadence.set_allowed(sim.db, "2")
    cadence.check(sim.db, sim._say)
    assert cadence.two(sim.db) and "Two Reels a day" in sim.said[-1][2]


def test_two_a_day_stored_without_your_switch_is_one_a_day_everywhere(sim):
    """A record of an earlier build: the screen said one while two were made."""
    sim.db.set_setting(cadence.STATE, json.dumps({"two": True}))
    assert not cadence.two(sim.db)
    sim.db.set_setting(cadence.STATE, json.dumps({"two": True, "allowed": 2}))
    assert cadence.two(sim.db)


def test_one_a_day_tapped_while_the_topics_are_counted_holds(sim, monkeypatch):
    from src import topic_intake
    count = topic_intake.state

    def slow(t):
        cadence.set_allowed(sim.db, "1")
        return count(t)
    monkeypatch.setattr(topic_intake, "state", slow)
    cadence.check(sim.db, sim._say)
    assert not cadence.two(sim.db) and cadence._setting(sim.db, cadence.STATE)["allowed"] == 1 and not sim.said


def test_the_switch_says_that_waiting_carousels_move(sim):
    first = _first(sim)
    _approve(sim, first)
    cadence.check(sim.db, sim._say)
    assert "1 waiting carousel moves to other times" in sim.said[-1][2]
    handler = control.make_command_handler(sim.db, lambda: None, lambda *a: "")
    assert "1 waiting carousel moves" in handler("v2.reelset", "1")[0]
    assert "waiting carousel" not in handler("v2.reelset", "1")[0]   # nothing changed this time


def _measured(s, n, day, platform="instagram", **metrics):
    """A Reel posted `day` days from the first night, with one platform's figures a day later."""
    from src import audience
    audience.ensure_schema(s.db)
    when = (START + timedelta(days=day, hours=12)).astimezone(UTC).isoformat()
    s.db.create_run(f"m{n}", f"t{n % 80:02d}")
    s.db.record_publication(f"t{n % 80:02d}", f"m{n}", "upload-post:reel", "published", {})
    with s.db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ?", (when, f"m{n}"))
        conn.execute("INSERT INTO audience_metrics (run_id, platform, snapshot, source, metrics_json, fetched_at) "
                     "VALUES (?, ?, '1d', 'test', ?, ?)", (f"m{n}", platform, json.dumps(metrics), when))


def _nights(s, *days):
    for day in days:
        Clock.at = at(3, day=day)
        cadence.check(s.db, s._say)
    return [t for _, key, t in s.said if key == "reels-compared"]


def test_after_14_days_at_two_a_day_reach_and_watch_time_are_compared_once(sim):
    """Production's rows: reach and watch time from Instagram, only views from Facebook, nothing from YouTube."""
    _nights(sim, 0)
    for n in range(4):
        _measured(sim, n, -5 - n, reach=900, ig_reels_avg_watch_time=12000)
        _measured(sim, 20 + n, -5 - n, "facebook", views=400)
    for n in range(5):
        _measured(sim, 10 + n, 2 + n, reach=600, ig_reels_avg_watch_time=9000)
        _measured(sim, 30 + n, 2 + n, "facebook", views=200)
    assert _nights(sim, *range(1, 16)) == []
    text, = _nights(sim, *range(16, 25))
    assert "Instagram: reach 900 before (4 Reels), 600 now (5 Reels); watched 12 s before (4 Reels), 9 s now" in text
    assert "Facebook: views 400 before (4 Reels), 200 now (5 Reels)" in text and "YouTube: no figures" in text
    assert "16 days at two Reels a day</b>, against the 14 days at one a day before" in text
    assert cadence.two(sim.db)                # it only tells


def test_a_comparison_with_too_few_reels_is_tried_again_later(sim):
    _nights(sim, 0)
    for n in range(3):
        _measured(sim, n, -5 - n, reach=900)
    for n in range(2):
        _measured(sim, 10 + n, 2 + n, reach=600)
    _measured(sim, 20, 3, "youtube", views=50)
    assert _nights(sim, 16, 17) == []
    _measured(sim, 12, 18, reach=600)
    text, = _nights(sim, 20, 21)
    assert "reach 900 before (3 Reels), 600 now (3 Reels)" in text and "<b>20 days" in text
    assert "YouTube: too few Reels measured (0 before, 1 now)" in text


def test_the_days_before_are_days_at_one_a_day(sim):
    """Two a day until day 10, one a day from there, two again on day 16: only those 6 days count as before."""
    _nights(sim, 0)
    pool, sim.pool = sim.pool, set()
    _nights(sim, 10)
    sim.pool = pool
    _nights(sim, 16)
    for n in range(4):
        _measured(sim, n, 5 + n, reach=100)   # at two a day
        _measured(sim, 10 + n, 11 + n, reach=900)
        _measured(sim, 20 + n, 18 + n, reach=600)
    text, = _nights(sim, 32)
    assert "reach 900 before (4 Reels), 600 now (4 Reels)" in text and "against the 6 days at one a day before" in text


@pytest.mark.parametrize("damaged", ["{not json", "[1, 2]", None, "3"])
def test_a_damaged_row_of_figures_does_not_stop_the_comparison(sim, damaged):
    _nights(sim, 0)
    for n in range(4):
        _measured(sim, n, -5 - n, reach=900)
        _measured(sim, 10 + n, 2 + n, reach=600)
    with sim.db._conn() as conn:
        conn.execute("UPDATE audience_metrics SET metrics_json = ? WHERE run_id = 'm0'", (damaged or "",))
    text, = _nights(sim, 16)
    assert "reach 900 before (3 Reels), 600 now (4 Reels)" in text


# ------------------------------------------------------------------------------------------------ the slots

def test_a_day_of_two_gives_the_earlier_slot_then_the_other_then_the_next_day(sim):
    now, taken = at(8), {ps.TWO_A_DAY}
    for expected in (et(12), et(19), et(12, day=1), et(19, day=1)):
        slot = ps.next_reel_slot(now, taken)
        assert slot == expected
        taken.add(slot)
    assert ps.next_reel_slot(now, {DAY}) == ps.reel_time(DAY + timedelta(days=1))   # one a day: a day, as before


def test_a_late_approval_of_the_first_leaves_the_second_its_slot(sim):
    _two(sim)
    first, second = _first(sim), _second(sim)
    Clock.at = at(12)                         # the 11:00 slot has passed
    assert _approve(sim, first) == et(12, day=1)
    assert _approve(sim, second) == et(19)
    Clock.at = at(18, 1)
    sim.coord.post_due()
    Clock.at = at(11, 1, day=1)
    sim.coord.post_due()
    sim.coord.post_due()                      # Sim refuses a second post of either
    assert list(sim.reels) == [second["run"], first["run"]]


def test_the_second_approved_first_takes_the_other_slot_not_the_firsts(sim):
    _two(sim)
    first, second = _first(sim), _second(sim)
    Clock.at = at(10)
    assert _approve(sim, second) == et(19) and _approve(sim, first) == et(12)


def test_a_rejected_second_frees_its_slot_the_same_day(sim):
    _two(sim)
    first, second = _first(sim), _second(sim)
    sim.db.update_approval_decision(second["run"], "rejected", decided_by="you")
    sim.coord._settle_decision(second["run"], second["topic"], "rejected")
    Clock.at = at(12)
    assert _approve(sim, first) == et(19)


@pytest.mark.parametrize("minute", [0, 5, 9])
def test_an_approved_first_not_booked_yet_keeps_the_last_slot_of_its_day(sim, minute):
    """Approved at 12:00 it is booked after its Undo time; the job that starts the second asks in between."""
    _two(sim)
    first = _first(sim)
    Clock.at = at(12)
    sim.db.update_approval_decision(first["run"], "approved", decided_by="you")
    Clock.at = at(12, minute)
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None
    Clock.at = at(12, 11)
    assert datetime.fromisoformat(sim.coord.schedule_run(first["run"])["scheduled_for"]) == et(19)


def test_an_approval_too_late_for_the_first_slot_counts_for_the_last_one(sim):
    """At 10:45 a Reel approved now is booked at 10:55, too late for 11:00: 18:00 is the one slot left."""
    _two(sim)
    first = _first(sim)
    Clock.at = at(10, 45)
    sim.db.update_approval_decision(first["run"], "approved", decided_by="you")
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None


def test_two_approvals_inside_one_undo_time_each_keep_a_slot(sim):
    _two(sim)
    first, other = _first(sim), _first(sim, topic="t01")
    for run in (first, other):
        sim.db.update_approval_decision(run["run"], "approved", decided_by="you")
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None
    Clock.at += timedelta(minutes=11)
    assert {_approve(sim, first), _approve(sim, other)} == {et(12), et(19)}


def _threads(s, monkeypatch, *runs):
    """A thread for each run that books it, on a connection of its own, and what each one was given."""
    import sqlite3
    import threading
    from contextlib import contextmanager

    @contextmanager
    def own():
        conn = sqlite3.connect(str(s.db.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()
    monkeypatch.setattr(s.db, "_conn", own)
    slots = {}

    def book(run):
        slots[run["run"]] = s.coord.schedule_run(run["run"])["scheduled_for"]
    return [threading.Thread(target=book, args=(run,), daemon=True) for run in runs], slots


@pytest.mark.parametrize("two", [True, False])
def test_two_reels_booked_at_the_same_moment_never_take_one_slot(sim, monkeypatch, two):
    """The first booking waits between choosing its slot and writing it; the other runs meanwhile, in its own thread."""
    import threading
    _two(sim, two)
    threads, slots = _threads(sim, monkeypatch, _first(sim), _first(sim, topic="t01"))
    chosen, choose = threading.Event(), sim.coord._reel_slot

    def slow(*a):
        slot = choose(*a)
        if not chosen.is_set():
            chosen.set()
            threading.Event().wait(1.5)
        return slot
    monkeypatch.setattr(sim.coord, "_reel_slot", slow)
    threads[0].start()
    assert chosen.wait(10)
    threads[1].start()
    for t in threads:
        t.join(60)
    assert len(slots) == 2 and len(set(slots.values())) == 2


@pytest.mark.parametrize("two", [True, False])
def test_a_long_recheck_of_one_reels_facts_holds_up_no_other_booking(sim, monkeypatch, two):
    """The first one's re-check (model calls, over a minute) goes on until the other is booked."""
    import threading
    _two(sim, two)
    first, other = _first(sim), _first(sim, topic="t01")
    threads, slots = _threads(sim, monkeypatch, first, other)
    checking, done = threading.Event(), threading.Event()

    def recheck(run, *a, **k):
        if run["run_id"] == first["run"]:
            checking.set()
            done.wait(120)
    monkeypatch.setattr(sim.coord, "_require_release", recheck)
    threads[0].start()
    assert checking.wait(10)
    threads[1].start()
    threads[1].join(20)
    booked = dict(slots)
    done.set()
    for t in threads:
        t.join(60)
    assert set(booked) == {other["run"]}      # while the first was still being checked
    assert len(slots) == 2 and len(set(slots.values())) == 2


def test_two_waiting_reviews_name_their_own_slots(sim):
    _two(sim)
    first, second = _first(sim), _second(sim)
    one, two = (publishable.schedule(sim.db, Clock.at, posting="slot", topic_id=r["topic"], run_id=r["run"])
                for r in (first, second))
    assert datetime.fromisoformat(one["slot"]) == et(12) and "slot_reason" not in one
    assert datetime.fromisoformat(two["slot"]) == et(19) and two["slot_reason"] == "the day's second Reel"


def test_slots_shows_both_reel_times_and_both_carousels_of_a_day(sim):
    text, _ = sim.pv.slots_screen(sim.db, now=at(6))
    assert "7 free Reel times" in text and text.count("🎬 Reel") == 7 and text.count("🖼 Carousel") == 7
    _two(sim)
    text, _ = sim.pv.slots_screen(sim.db, now=at(6))
    assert "14 free Reel times" in text and text.count("🖼 Carousel") == 14


# ------------------------------------------------------------------------------------------------ the second episode

def test_the_second_episode_starts_once_after_the_first_and_only_in_time(sim):
    def plan():
        return cadence.plan_second(sim.db, sim._say, sim.quota)
    Clock.at = at(8)
    _two(sim)
    assert plan() is None                     # no daily run yet: never in its place
    first = _first(sim)
    _two(sim, False)
    assert plan() is None                     # one a day
    _two(sim)
    assert plan()["slot"] == et(19).isoformat()
    Clock.at = at(12)                         # 11:00 has passed: the one slot left is the open review's
    assert plan() is None
    sim.db.update_approval_decision(first["run"], "rejected", decided_by="you")
    Clock.at = at(13, 1)                      # 18:00 less the 3 hours a run may take and 2 for the review
    assert plan() is None
    Clock.at = at(13)
    assert plan()
    assert not sim.said


def test_only_one_second_episode_a_day_also_after_a_restart(sim):
    _two(sim)
    _first(sim)
    second = _second(sim)
    sim.db.update_run(second["run"], "failed", error="x")
    sim.restart()
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None


def test_open_reviews_each_need_a_slot_first(sim):
    _two(sim)
    _first(sim, topic="t00")
    _first(sim, topic="t01")
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None


def test_the_second_topic_is_of_another_region_and_theme_and_never_a_second_sensitive_one(sim, monkeypatch):
    _two(sim)
    first = sim.db.get_topic_by_id(_first(sim)["topic"])
    ranked = sim.db.ranked_topics()

    def rank(*changes):
        out = [{**t, **c} for t, c in zip(ranked, changes, strict=False)]
        monkeypatch.setattr(sim.db, "ranked_topics", lambda: out)
        return cadence.plan_second(sim.db, sim._say, sim.quota)
    other = {"region_group": "Atlantis", "sub_theme": "Another theme"}
    same_region, same_theme = ({**other, key: first[key]} for key in ("region_group", "sub_theme"))
    assert rank(same_region, same_theme, other)["topic"] == ranked[2]["id"]
    get = sim.db.get_topic_by_id
    monkeypatch.setattr(sim.db, "get_topic_by_id", lambda i: {**get(i), "sensitivity": ["deaths"]})
    assert rank({**other, "sensitivity": ["war"]}, other)["topic"] == ranked[1]["id"]
    assert rank(same_region) is None
    text = cadence.screen(sim.db)[0]
    assert "another region and theme, and a sensitive topic a clear day" in text and not sim.said   # shown only


def test_a_second_episode_without_facts_makes_no_third_topic(db, tmp_path, monkeypatch):
    from tests.test_rc_llmfail_2026_12_07 import _coordinator

    from src import asset_pipeline, topic_intake
    from src.fact_sheet import FactStarvedTopicError
    made = []

    def produce(topic, *a, **k):
        made.append(topic["id"])
        raise FactStarvedTopicError("only 2 facts")
    monkeypatch.setattr(asset_pipeline, "first_ready", lambda topics, *a, **k: topics[0])
    monkeypatch.setattr(topic_intake, "pictures", lambda *a: topic_intake.Intake(topic_intake.IN))
    said = []
    monkeypatch.setattr(main, "_notice", lambda owner, text, **k: said.append(text))
    coordinator = _coordinator(db, tmp_path, monkeypatch, produce)
    cadence.claim(db, {"topic": "01_topic", "slot": et(19).isoformat()})
    # an id of its own: ids are made from the second a run starts in, and this topic starts twice
    second = {"named": True, "offered": True}       # as the bot starts it: it chose the topic, nobody asked for it
    assert coordinator.run_cycle("01_topic", dry_run=True, run_id="run_second", **second)["status"] == "skipped"
    assert made == ["01_topic"]
    assert "The day's second episode is not made" in said[-1] and "No other topic" not in said[-1]
    db.set_setting(cadence.SECOND, "{}")      # any other run goes on to the next topic, as before
    db.requeue_topic("01_topic")
    coordinator.run_cycle("01_topic", dry_run=True, run_id="run_other", **second)
    assert made[:3] == ["01_topic", "01_topic", "02_topic"]
    made.clear()
    db.requeue_topic("01_topic")              # rc100: a topic you named is made, or none
    coordinator.run_cycle("01_topic", dry_run=True, named=True, run_id="run_asked")
    assert made == ["01_topic"] and "You asked for this topic, so no other is made instead." in said[-1]


# ------------------------------------------------------------------------------------------------ money

def _spent(s, table, days_ago, cost, **row):
    when = (Clock.at - timedelta(days=days_ago)).astimezone(UTC).isoformat()
    fields = {"llm_usage": {"model": "m", "input_tokens": 1, "output_tokens": 1, "web_searches": 0},
              "media_usage": {"provider": "kling-3.0"}}[table] | {"cost_usd": cost, "created_at": when} | row
    with s.db._conn() as conn:
        conn.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                     tuple(fields.values()))


def _record(s, n=4):
    for i in range(n):
        with s.db._conn() as conn:
            conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) "
                         "VALUES (?, ?, 'published', '', '')", (f"old{i}", f"t{30 + i}"))
            conn.execute("INSERT INTO approvals (run_id, topic_id, decision, created_at) VALUES (?, ?, 'approved', ?)",
                         (f"old{i}", f"t{30 + i}", (Clock.at - timedelta(days=i + 1)).astimezone(UTC).isoformat()))


@pytest.mark.parametrize("setting, table, row, words", [
    ("PAID_FALLBACK_HEAVY_MONTHLY_USD", "llm_usage", {"task": "paid-fallback:heavy"}, "writing and checks"),
    ("PAID_FALLBACK_LIGHT_MONTHLY_USD", "llm_usage", {"task": "paid-fallback:light"}, "photos and sound"),
    ("CLAUDE_MONTHLY_BUDGET_USD", "llm_usage", {"task": "script_writing"}, "Claude cap"),
    ("OPENAI_MONTHLY_BUDGET_USD", "llm_usage", {"task": "openai-fallback:heavy"}, "OpenAI cap"),
    ("MEDIA_MONTHLY_BUDGET_USD", "media_usage", {}, "motion cap")])
def test_no_second_episode_when_a_cap_would_stop_the_first_ones_to_come(sim, monkeypatch, setting, table, row, words):
    """On 4 January, 27 days are left and an episode costs $1: 1.2 for each of them and 2 more, $34.40."""
    _two(sim)
    _first(sim)
    with sim.db._conn() as conn:
        conn.execute("DELETE FROM approvals")
    _record(sim)
    _spent(sim, table, 1, 4.0, **row)         # four episodes: $1 each, $4 spent this month
    monkeypatch.setattr(config, setting, 38.41)
    assert cadence.plan_second(sim.db, sim._say, sim.quota)
    monkeypatch.setattr(config, setting, 38.39)
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None
    assert len(sim.said) == 1 and words in sim.said[0][2] and "The first one of each day goes on" in sim.said[0][2]
    monkeypatch.setattr(config, setting, 20.0)
    Clock.at += timedelta(days=1)
    cadence._skip(sim.db, DAY + timedelta(days=1), cadence._too_dear(sim.db, sim.quota, Clock.at), sim._say)
    assert len(sim.said) == 1                 # the same cap, the same month: said once


def test_what_gemini_cost_before_its_price_doubles_counts_double_after(sim, monkeypatch):
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 36.0)
    for day, fits in ((datetime(2026, 12, 4, 12, tzinfo=UTC), True), (datetime(2027, 1, 4, 12, tzinfo=UTC), False)):
        Clock.at = day
        with sim.db._conn() as conn:
            conn.execute("DELETE FROM approvals")
            conn.execute("DELETE FROM runs")
            conn.execute("DELETE FROM llm_usage")
        _record(sim)
        _spent(sim, "llm_usage", 5, 4.0, task="paid-fallback:heavy")   # last month: $1 an episode
        assert (cadence._too_dear(sim.db, lambda: False, Clock.at) == "") is fits


def test_the_voice_plan_is_counted_and_an_unreadable_one_is_asked_again(sim):
    _two(sim)
    _first(sim)
    with sim.db._conn() as conn:
        conn.execute("DELETE FROM approvals")
    _record(sim)
    _spent(sim, "media_usage", 1, 0, provider="elevenlabs", units=2800)
    _spent(sim, "media_usage", 1, 0, provider="elevenlabs-music", units=6000)   # 2,200 credits an episode
    plan = {"used": 0, "limit": 2200 * 14, "resets": (Clock.at + timedelta(days=10)).timestamp()}
    assert cadence.plan_second(sim.db, sim._say, lambda: None) is None and not sim.said
    assert "the voice plan cannot be read" in cadence.screen(sim.db)[0]
    assert cadence.plan_second(sim.db, sim._say, lambda: plan)                  # 1.2 for each of ten days, and 2
    assert cadence.plan_second(sim.db, sim._say, lambda: {**plan, "used": 1}) is None
    assert "voice plan" in sim.said[0][2]
    month = {**plan, "resets": None}          # no date given: a whole month is kept for
    assert "of the 31 days" in cadence._too_dear(sim.db, lambda: month, Clock.at)


def test_the_last_days_of_a_month_are_named_as_they_are(sim, monkeypatch):
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 4.5)
    said = []
    for day in (29, 30, 31):
        Clock.at = datetime(2027, 1, day, 12, tzinfo=UTC)
        with sim.db._conn() as conn:
            conn.execute("DELETE FROM approvals")
            conn.execute("DELETE FROM runs")
            conn.execute("DELETE FROM llm_usage")
        _record(sim)
        _spent(sim, "llm_usage", 1, 4.0, task="paid-fallback:heavy")
        said.append(cadence._too_dear(sim.db, lambda: False, Clock.at).split("is kept for ")[1])
    assert said == ["the first episodes of the 2 days left", "the first episode of the 1 day left",
                    "today's own episodes"]


def test_with_a_cap_and_no_record_of_costs_there_is_no_second_episode_yet(sim, monkeypatch):
    _two(sim)
    _first(sim)
    monkeypatch.setattr(config, "MEDIA_MONTHLY_BUDGET_USD", 50.0)
    assert cadence.plan_second(sim.db, sim._say, sim.quota) is None
    assert "known from 3 episodes on" in cadence.screen(sim.db)[0]


# ------------------------------------------------------------------------------------------------ carousels and grids

def test_a_day_of_two_reels_has_two_carousels_between_them_and_one_facebook_grid(sim):
    tuesday = DAY + timedelta(days=1)
    assert cadence.carousel_slots(sim.db)(tuesday) == [ps.carousel_time(tuesday)]
    _two(sim)
    pair = cadence.carousel_slots(sim.db)(tuesday)
    assert pair == [et(8, 30, day=1), et(15, 30, day=1)]
    first, second = (ps.carousel_mark(s) for s in pair)
    both, one = ("instagram", "facebook"), ("instagram",)
    for mark, planned, reach in ((None, [], (both, both)), (None, pair[:1], (both, one)), (first, [], (both, one)),
                                 ("2027-01-04 15:30", [], (both, both))):
        assert tuple(ps.carousel_platforms(ps.second_of_day(s, mark, planned)) for s in pair) == reach
    assert ps.carousel_platforms(et(8, 30)) == one   # Monday is not a grid day
    assert ps.second_of_day(pair[1], first, []) == pair[1]   # the same moment, for every plan and mark
    assert ps.carousel_taken(first, pair[0]) and not ps.carousel_taken(first, pair[1])
    assert ps.carousel_taken(second, pair[0]) and ps.carousel_taken("2027-01-05", pair[1])   # an earlier release's mark


@pytest.mark.parametrize("hours, slot", [(1.0, "15:30"), (4.5, "08:30")])
def test_facebook_grids_go_on_when_only_one_reel_a_day_is_made(tmp_path, monkeypatch, hours, slot):
    """Two a day is on, no second episode is made, and each Reel posts at 12:00 (approved at 09:00) or, approved late,
    at 19:00: its carousel then always takes the same slot of a later day, and that day's grid goes to Facebook."""
    s = Sim(tmp_path / "s", monkeypatch.setattr, ready=40, sensitive=0, days=14,
            decide=lambda d, n: (hours, "approve"))
    monkeypatch.setattr(cadence, "plan_second", lambda *a, **k: None)
    try:
        s.run()
        grids = [at_.astimezone(ET) for at_, on in s.carousels.values() if "facebook" in on]
        assert s.problems() == [] and {f"{g:%a}" for g in grids} == {"Tue", "Wed", "Thu"} and len(grids) >= 4
        assert {f"{g:%H:%M}" for g in grids} == {slot}
    finally:
        s.close()


def test_back_at_one_a_day_a_carousel_still_keeps_off_a_reel_booked_at_its_time(sim):
    tuesday = DAY + timedelta(days=1)
    _two(sim, False)
    sim.db.create_run("r", "t00")
    sim.db.add_scheduled_post("r", "reel", ps.carousel_time(tuesday).astimezone(UTC).isoformat(), [])
    slots = cadence.carousel_slots(sim.db)
    assert slots(tuesday) == ps.carousel_pair(tuesday)
    assert slots(tuesday + timedelta(days=1)) == [ps.carousel_time(tuesday + timedelta(days=1))]


# ------------------------------------------------------------------------------------------------ the daemon

@pytest.fixture
def daemon(sim, request, monkeypatch):
    request.getfixturevalue("daemon_env")   # after sim, which makes a real coordinator
    calls = []
    _two(sim)
    _first(sim)
    coordinator = main.PipelineCoordinator()   # daemon_env's stand-in
    coordinator.db, coordinator.topic_engine = sim.db, sim.coord.topic_engine
    coordinator.audio_engine.eleven_key = ""
    coordinator.telegram_bot.service_stopped = lambda: None
    def worker(fmt, **kw):
        if (dispatch := kw.pop("dispatch", None)) and dispatch(lambda: True) is None:
            return {"status": "deferred"}
        calls.append((fmt, kw))
        return {"status": "failed"}

    monkeypatch.setattr(main, "run_in_worker", worker)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(main, "resume_reviews", lambda *a, **k: None)

    def job(*args):
        main.main(["daemon", "--time", "07:00", *args])
        jobs = wiring.FakeScheduler.instances[-1].jobs
        return next((f for f, *_ in jobs if getattr(f, "__name__", "") == "second_episode"), None)
    return job, calls


def test_the_daemon_makes_the_second_episode_in_a_worker_by_its_topic(daemon, sim):
    job, calls = daemon
    run = job()
    run()
    assert not calls   # rc98: while videos are made ahead, the stock has the day's second one
    sim.db.set_setting("stock-target", "0")
    run()
    run()                                     # ten minutes later
    assert len(calls) == 1 and calls[0][0] == "reel"
    assert calls[0][1]["extra"] == ["--topic-id", cadence._setting(sim.db, cadence.SECOND)["topic"], "--offered"]


@pytest.mark.parametrize("why", ["paused", "queued", "batch"])
def test_the_daemon_waits_with_it_while_paused_or_other_runs_wait(daemon, sim, monkeypatch, why):
    job, calls = daemon
    if why == "paused":
        monkeypatch.setattr(main, "is_paused", lambda db: True)
    elif why == "queued":
        control.queue_manual_run(sim.db, {"content_format": "reel", "resume": None, "extra": [
            "--topic-id", "t00", "--regenerate-from", sim.runs[0]["run"]]})
    else:
        sim.db.set_setting("produce_remaining", "2")
        monkeypatch.setattr(main, "batch_live", lambda db: True)
    job()()
    assert not cadence._setting(sim.db, cadence.SECOND)


def test_a_dry_run_daemon_never_makes_a_second_episode(daemon):
    assert daemon[0]("--dry-run") is None


# ------------------------------------------------------------------------------------------------ whole weeks

@pytest.mark.parametrize("seed", [0, 1])
def test_two_weeks_of_late_rejected_and_failed_episodes_and_a_day_off(tmp_path, monkeypatch, seed):
    s = Sim(tmp_path / "s", monkeypatch.setattr, ready=40, days=14, **{**simulate.mixed(seed), "off": {6}}).run()
    try:
        assert s.problems() == []
        n = s.numbers()
        assert n["second"] >= 4 and n["expired"] == 0
        for day in {et_day for et_day in (a.astimezone(ET).date() for a, _ in s.carousels.values())}:
            feed_day_taken(s.db, day)   # reads both carousels of a day
    finally:
        s.close()


def test_the_choice_of_a_sensitive_topic_reads_the_slots_of_two_a_day(sim):
    """selection_problem works on a connection its caller holds, and sees today's second slot."""
    _two(sim)
    sim.db.create_run("r", "t05")
    sim.db.add_scheduled_post("r", "reel", et(12).astimezone(UTC).isoformat(), [])
    Clock.at = at(8)
    with sim.db._conn() as conn:
        assert topic_policy.selection_problem(conn, sim.db.get_topic_by_id("t01"), Clock.at) == ""
        assert ps.next_reel_slot(Clock.at, cadence.taken(conn, sim.db.list_scheduled_posts(("pending",)))) == et(19)
