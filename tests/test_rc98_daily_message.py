"""The day in one message (rc98, src/daily_message.py): what it says is what the records say, for a day of each kind; it
fits a phone screen, comes once a day and never rings."""
import re
from datetime import UTC, datetime, timedelta

import pytest

from src import autopilot, daily_message, message_table, notifications, recovery

NOW = datetime(2027, 1, 5, 14, 0, tzinfo=UTC)   # Tuesday 08:00
SCRIPT = "RuntimeError: Script rejected by guardrail: 'graphic: 23 is not in the fact sheet'"


@pytest.fixture
def world(db, monkeypatch):
    db.set_setting(autopilot.LIVE, "1")
    monkeypatch.setattr("src.config.ANTHROPIC_API_KEY", "")
    monkeypatch.setattr("src.config.TIMEZONE", "Etc/GMT+6")
    monkeypatch.setattr("src.release_info.release_label", lambda *a: "v98")
    monkeypatch.setattr(recovery, "_ready", lambda tid: True)
    monkeypatch.setattr(recovery, "_set_of", lambda tid: "one")
    monkeypatch.setattr("src.cadence.ready_topics", lambda db: (5, 0))
    recovery.release_seen(db, NOW - timedelta(days=30))
    return db


def run(db, tid, status, error=None, at=NOW - timedelta(hours=1), topic="in_production"):
    name = f"run_{tid}_{int(at.timestamp())}"
    db.create_run(name, tid)
    db.update_run(name, status, error=error)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?1, updated_at = ?1 WHERE run_id = ?2", (at.isoformat(), name))
    db.record_topic_status(tid, topic, run_id=name)
    return name


def plain(text):
    return re.sub(r"<[^>]+>", "", text)


def test_a_day_with_a_failure_and_a_video(world):
    failed = run(world, "01_topic", "failed", SCRIPT, topic="failed")
    recovery.note(world, failed, NOW)
    name = run(world, "02_topic", "pending_approval")
    world.record_approval(name, "02_topic")
    said = plain(daily_message.text(world, NOW))
    assert said.startswith("☀️ Tuesday 05 Jan")
    assert "❌ Topic 1: stopped: it did not pass its checks" in said and "🎬 Topic 2: waits for you" in said
    assert "Waits for you: 1\n• Topic 2" in said
    assert "Topic 1: it did not pass its checks. The bot tries it again by itself, from Wed 06 Jan on." in said
    assert "5 topics ready" in said


def test_a_quiet_day(world):
    said = plain(daily_message.text(world, NOW))
    assert "• nothing" in said and "Waits for you: nothing" in said and "Stuck" not in said


def test_a_paused_day_and_a_stop_are_said(world):
    from src.control import PAUSED_KEY
    for n, tid in enumerate(("01_topic", "02_topic", "03_topic")):
        run(world, tid, "failed", SCRIPT, NOW - timedelta(hours=2, minutes=n), "failed")
    world.set_setting(PAUSED_KEY, "true")
    said = plain(daily_message.text(world, NOW))
    assert "Everything is paused." in said and "No run starts. The same failure on 3 topics" in said


def test_a_topic_left_to_you_is_named_first_and_for_a_week(world):
    name = run(world, "01_topic", "failed", SCRIPT, topic="failed")
    row = recovery.note(world, name, NOW)
    recovery._keep(world, "01_topic", {**row, "state": recovery.OVER})
    assert "yours, on Queue" in daily_message.stuck(world, NOW)[0]
    assert daily_message.stuck(world, NOW + timedelta(days=8)) == []


def test_the_money_is_the_records_money(world):
    for at, usd in ((NOW - timedelta(days=1), 1.25), (NOW, 0.5), (NOW - timedelta(days=9), 4)):
        world.record_media_usage("kling-3.0", "x", usd, run_id="r")
        with world._conn() as conn:
            conn.execute("UPDATE media_usage SET created_at = ? WHERE cost_usd = ?", (at.isoformat(), usd))
    assert "$1.25 yesterday, $1.75 this month" in daily_message.text(world, NOW)


def test_a_full_day_fits_a_screen(world):
    for n in range(12):
        tid = f"0{n % 3 + 1}_topic"
        run(world, tid, ("failed", "rejected", "published", "regenerate")[n % 4], SCRIPT, NOW - timedelta(minutes=n))
    said = plain(daily_message.text(world, NOW))
    assert len(said) < 1100 and len(said.splitlines()) <= 26 and "more" in said


def test_it_comes_once_a_day_silently_and_replaces_the_last(world):
    sent = []

    def notify(text, **k):
        sent.append((text, k))
    assert daily_message.send(world, notify, NOW)
    assert not daily_message.send(world, notify, NOW + timedelta(hours=1))   # a restart at the same time
    assert daily_message.send(world, notify, NOW + timedelta(days=1))
    assert len(sent) == 2
    assert message_table.find(daily_message.KEY).where == message_table.WAITS
    notifications.post(world, "info", daily_message.KEY, "a", "b", replace=True)
    assert notifications.post(world, "info", daily_message.KEY, "c", "d", replace=True)["push"] is False


def test_switched_off_or_on_the_test_bot_there_is_none(world):
    autopilot.switch(world, False)
    assert not daily_message.send(world, lambda *a, **k: 1 / 0, NOW)


def test_a_fault_never_reaches_the_heartbeat(world, monkeypatch):
    monkeypatch.setattr(daily_message, "text", lambda *a: 1 / 0)
    assert daily_message.send(world, lambda *a, **k: None, NOW) is False
