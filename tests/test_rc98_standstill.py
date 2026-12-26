"""One ring a day when the channel is about to stand still (rc98, src/standstill.py): asked of the outcome, by day,
with the reason in plain words and the button that helps; never on a day in order."""
from datetime import UTC, datetime, timedelta

import pytest

from src import autopilot, control, message_table, recovery, standstill
from src.telegram_bot import INTERRUPTED_ERROR

NOW = datetime(2027, 1, 5, 15, 0, tzinfo=UTC)   # Tuesday 09:00; the slots are 11:00 and 18:00, one a day


@pytest.fixture
def world(db, monkeypatch):
    for name, value in {"POST_TIMEZONE": "America/New_York", "TIMEZONE": "Etc/GMT+6", "DAILY_RUN_TIME": "07:00",
                        "REEL_POST_TIMES": ["12:00", "19:00"], "POST_SCHEDULING": True, "ANTHROPIC_API_KEY": "",
                        "TELEGRAM_CLEAN_CHAT": True}.items():
        monkeypatch.setattr(f"src.config.{name}", value)
    db.set_setting(autopilot.LIVE, "1")
    monkeypatch.setattr("src.release_info.release_label", lambda *a: "v98")
    db.said = []
    return db


def run(db, name, status, hours, topic="01_topic", error=""):
    at = (NOW - timedelta(hours=hours)).isoformat()
    db.create_run(name, topic)
    db.update_run(name, status, error=error)
    if status not in ("failed", "timed_out"):
        db.record_approval(name, topic)
        if status == "scheduled":
            db.update_approval_decision(name, "approved")
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?1, updated_at = ?1 WHERE run_id = ?2", (at, name))
        conn.execute("UPDATE approvals SET created_at = ? WHERE run_id = ?", (at, name))


def book(db, name, days):
    at = datetime(2027, 1, 5, 17, 0, tzinfo=UTC) + timedelta(days=days)
    db.add_scheduled_post(name, "reel", at.isoformat(), [])


def tend(db, now=NOW):
    return standstill.tend(db, lambda text, **k: db.said.append((text, k)), now)


def test_a_day_in_order_is_silent(world):
    run(world, "run_a", "scheduled", 25)
    book(world, "run_a", 0)
    run(world, "run_b", "pending_approval", 2, "02_topic")   # this morning's: it has rung by itself, and is tomorrow's
    assert standstill.check(world, NOW) is None and not tend(world)


def test_it_rings_the_morning_before_an_evening_slot_once_a_day(world):
    run(world, "run_a", "scheduled", 30)
    book(world, "run_a", 0)
    run(world, "run_x", "failed", 2, "02_topic", "ConnectionError: Max retries exceeded")
    assert tend(world) and not tend(world, NOW + timedelta(hours=3))
    text, kw = world.said[0]
    assert "No Reel for Wed 06 Jan" in text
    assert "A service that the videos need does not answer: one run has stopped since Tue 05 Jan" in text
    assert kw["key"] == "standstill" and message_table.find("standstill").where == message_table.RINGS
    assert not tend(world, NOW + timedelta(hours=13))   # 22:00: not at night
    assert tend(world, NOW + timedelta(days=1))


def test_finished_videos_nobody_decides_on_ring_too(world):
    run(world, "run_a", "pending_approval", 26)
    run(world, "run_b", "pending_approval", 25, "02_topic")
    assert tend(world)
    text, kw = world.said[0]
    assert "2 finished videos wait for your decision" in text and kw["actions"][0]["callback_data"] == "creviews:"


@pytest.mark.parametrize("error, reason, button", [
    ("RuntimeError: Script rejected by guardrail: x", "do not pass the bot's own checks", "cstat:"),
    (INTERRUPTED_ERROR, "crash or run out of time", "cstat:"),
    ("MissingAssetsError: Only 8 of the 19 approved photos", "pictures of the topics tried", "qrefresh:"),
    ("FactStarvedTopicError: too few verified facts", "too few facts", "qrefresh:")])
def test_each_reason_in_plain_words_with_its_button(world, error, reason, button):
    run(world, "run_x", "failed", 2, error=error)
    assert tend(world)
    text, kw = world.said[0]
    assert reason in text and "Error" not in text and [a["callback_data"] for a in kw["actions"]] == [button]


def test_no_topic_ready_and_a_stop_have_their_own_buttons(world, monkeypatch):
    found = standstill.check(world, NOW)
    assert "No topic is ready" in found["why"] and found["actions"][0]["callback_data"] == "qrefresh:"
    for n in range(5):
        run(world, f"run_{n}", "failed", 5 - n, error=f"RuntimeError: fault {n}")
    assert standstill.check(world, NOW)["actions"][0]["callback_data"] == "v2.selfgo:"


def test_a_worker_that_died_before_its_run_is_a_reason(world):
    autopilot.ended(world, NOW - timedelta(hours=1), "died")
    assert "crash" in standstill.check(world, NOW)["why"]


def test_a_pause_is_said_once_and_it_leaves_when_all_is_well(world):
    from src import notifications
    world.set_setting(control.PAUSED_KEY, "true")
    assert tend(world) and not tend(world, NOW + timedelta(days=1))
    assert world.said[0][1]["actions"][0]["callback_data"] == "cresume:"
    notifications.post(world, "needs", "standstill", "a", "b")
    world.set_setting(control.PAUSED_KEY, "false")
    run(world, "run_b", "pending_approval", 1)
    assert not tend(world) and not notifications.has_open(world, "standstill")


def test_it_is_silent_on_the_test_bot_and_when_the_day_has_rung_for_it(world):
    from src import notifications
    notifications.post(world, "needs", "queue-empty", "No video today", "x", now=NOW.timestamp())
    assert standstill.check(world, NOW) and not tend(world)
    world.set_setting(autopilot.LIVE, "")
    assert standstill.check(world, NOW) is None


def test_every_cause_has_its_words():
    assert set(standstill.REASONS) == {recovery.PROVIDER, recovery.PICTURES, recovery.FACTS, recovery.CRASH,
                                       recovery.SCRIPT}
