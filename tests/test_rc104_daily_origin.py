"""Home and the daemon must agree about which run the operator cancelled or which one failed."""
from datetime import UTC, datetime, timedelta

import pytest

from src import autopilot, config, recovery, today

NOW = datetime(2026, 12, 30, 17, 30, tzinfo=UTC)


@pytest.fixture
def due(db, monkeypatch):
    db.set_setting(autopilot.LIVE, "1")
    monkeypatch.setattr(autopilot, "active", lambda db: True)
    monkeypatch.setattr(autopilot, "stopped", lambda db, now: False)
    monkeypatch.setattr(autopilot, "money", lambda *a: "")
    monkeypatch.setattr(autopilot, "ready", lambda *a: True)
    monkeypatch.setattr(config, "AUTOPILOT_STARTS_PER_DAY", 3)
    monkeypatch.setattr(config, "run_deadline_limits", lambda: (600, 1200))
    monkeypatch.setattr(recovery, "direct", lambda *a: None)
    monkeypatch.setattr("src.stock.full", lambda db: False)
    monkeypatch.setattr(today, "due_time", lambda *a: NOW - timedelta(minutes=90))
    return db


def _run(db, name, status, *, at=NOW):
    db.create_run(name, "01_topic")
    db.update_run(name, status, script_payload={"title": name})
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at=? WHERE run_id=?", (at.isoformat(), name))


@pytest.mark.parametrize("status", ["cancelled", "timed_out", "failed"])
def test_a_manual_failure_after_the_daily_slot_does_not_replace_the_real_reason(due, status):
    _run(due, "Handpicked", status)
    autopilot.looked(due, NOW, "no topic is ready")
    words = today.video(due, NOW.timestamp())
    assert due.run_name("Handpicked") not in words.line and "no topic is ready" in words.line
    assert "stopped before" not in words.line and "was cancelled" not in words.line
    assert not words.ok


def test_cancel_by_hand_stops_only_that_run(due):
    _run(due, "Handpicked", "cancelled")
    assert "no other video" not in autopilot.after_cancel(due, "Handpicked", NOW)
    assert autopilot.next_start(due, NOW, lambda: False) == ({"what": "again"}, "")


@pytest.mark.parametrize("kind", ["daily", "second", "again", "resume", "version"])
def test_a_crash_before_the_return_value_does_not_lose_the_worker_identity(due, monkeypatch, kind):
    import main

    receipt = autopilot.started(due, NOW, kind)
    _run(due, "Morning", "producing", at=NOW - timedelta(days=int(kind == "resume")))
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", receipt or "older worker")
    main.claim_run(due, "Morning")
    due.update_run("Morning", "cancelled")
    _run(due, "LaterManual", "failed", at=NOW + timedelta(minutes=1))
    assert autopilot.day(due, NOW)["starts"][-1]["run"] == "Morning"
    assert autopilot.next_start(due, NOW, lambda: False) == (None, "you cancelled today's run")
    assert "no other video" in autopilot.after_cancel(due, "Morning", NOW)
    assert "no other video" not in autopilot.after_cancel(due, "LaterManual", NOW)
    words = today.video(due, NOW.timestamp()).line
    assert "cancelled" in words and "LaterManual" not in words


def test_a_manual_retry_of_the_same_run_cannot_inherit_its_first_start(due, monkeypatch):
    import main

    receipt = autopilot.started(due, NOW, "daily")
    _run(due, "Retried", "producing")
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", receipt)
    main.claim_run(due, "Retried")
    assert autopilot.day(due, NOW)["starts"][0]["run"] == "Retried"
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "different")
    main.claim_run(due, "Retried")
    due.update_run("Retried", "cancelled")
    assert len(autopilot.day(due, NOW)["starts"]) == 1
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}


def test_the_day_does_not_guess_an_owner_for_an_old_receipt_or_a_launch_with_no_run(due):
    import json

    first = autopilot.started(due, NOW, "daily")
    day = autopilot.day(due, NOW)
    day["starts"][0].pop("attempt", None)
    due.set_setting(autopilot.LOG, json.dumps(day))
    _run(due, "Manual", "cancelled")
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}
    assert first != autopilot.started(due, NOW, "again")
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}


def test_a_run_from_yesterday_and_a_documentary_do_not_cancel_todays_attempt(due):
    _run(due, "Late", "cancelled")
    autopilot.started(due, NOW - timedelta(days=1), "daily", "Late")
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}
    due.create_run("Feature", "02_topic", content_format=config.LONG_RUN)
    due.update_run("Feature", "cancelled")
    autopilot.started(due, NOW, "daily", "Feature")
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}
