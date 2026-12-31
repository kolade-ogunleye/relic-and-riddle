"""Pausing automatic work preserves booked posts and the operator's one-off requests."""
from datetime import UTC, datetime

import pytest

from src import autopilot, control, day_worker, idea_pool, telegram_ui, today


def _buttons(reply):
    return {b["callback_data"]: b["text"] for row in reply[1] for b in row}


def test_both_pause_choices_and_resume_follow_the_current_mode_after_restart(db, monkeypatch):
    from src.db import PipelineDatabase

    monkeypatch.setattr(control, "count_wait", lambda: 0)
    handle = control.make_command_handler(db, lambda: None, lambda: "07:00")
    before = handle("cpause", "")
    keys = _buttons(before)
    assert "cpause" in telegram_ui.SCREENS and not telegram_ui.replayable("cpause")
    assert "Stop making" in keys["cpause:making"] and "Stop everything" in keys["cpause:all"]
    assert all(len(t) <= 28 for t in keys.values())
    assert not control.is_paused(db) and db.get_setting("making_paused") != "true"
    answer = handle("cpause", "making")
    assert "Making paused" in answer[0] and "Scheduled posts stay on" in answer[0]
    assert "Resume making" in _buttons(answer)["cresume:making"]
    assert "cpause:" in _buttons(answer)
    other = PipelineDatabase(db.db_path)
    assert control.making_paused(other) and not control.is_paused(other)
    assert "making" in today.not_in_order(other).lower()
    assert "posts stay on" in today.video(other).line
    assert control.queue_wait_reason(other, {"batch": True})
    assert not control.queue_wait_reason(other, {"batch": False})
    handle("cresume", "")  # an old full resume must not remove a newer making pause
    assert control.making_paused(other)
    answer = handle("cresume", "making")
    assert "Making resumed" in answer[0] and not control.making_paused(other)
    handle("cpause", "all")
    handle("cpause", "making")
    handle("cresume", "making")
    assert control.is_paused(other)
    handle("cresume", "")
    assert not control.making_paused(other)
    handle("cpause", "unknown")
    assert not control.making_paused(other)


@pytest.mark.parametrize("full", [False, True])
def test_automatic_advice_and_the_busy_worker_explain_the_correct_pause(db, monkeypatch, full):
    from src import daily_message

    now = datetime.now(UTC)
    db.set_setting("scheduler_paused" if full else "making_paused", "true")
    monkeypatch.setattr(autopilot, "active", lambda db: True)
    monkeypatch.setattr(idea_pool, "auto", lambda db: True)
    word = "everything" if full else "making"
    assert autopilot.next_start(db, now, lambda: False) == (None, word + " is paused")
    assert day_worker.held(db, now) == word + " is paused"
    assert day_worker._ends(db)
    assert idea_pool._goes_first(db, True) == word + " is paused"
    assert word in autopilot.after_cancel(db, "run", now).lower()
    assert word in today.video(db, now.timestamp()).line.lower()
    monkeypatch.setattr(daily_message, "_next", lambda *a: [])
    assert word + " is paused" in daily_message.text(db, now).lower()
    assert not control.startable_manual_run(db)
    control.queue_manual_run(db, {"batch": True})
    assert not control.startable_manual_run(db)
    manual = {"content_format": "reel", "extra": None, "resume": "chosen"}
    control.queue_manual_run(db, manual)
    assert control.startable_manual_run(db) == manual
