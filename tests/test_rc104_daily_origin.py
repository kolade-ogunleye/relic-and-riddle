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


@pytest.mark.parametrize("launch", ["broken", "2026-12-30T17:30", "2026-12-31T11:30:00+00:00"])
def test_unusable_receipt_does_not_take_over_the_day(due, launch):
    import json
    _run(due, "Older", "pending_approval", at=NOW - timedelta(days=1))
    autopilot.started(due, NOW)
    log = autopilot.day(due, NOW)
    log["starts"][0].update(run="Older", at=launch)
    due.set_setting(autopilot.LOG, json.dumps(log))
    assert not today.began_since(due, (NOW - timedelta(hours=12)).timestamp())
    assert not autopilot.latest_run(due, NOW)


@pytest.mark.parametrize("status", ["pending_approval", "approved", "scheduled", "published", "producing"])
def test_a_retry_first_made_yesterday_counts_on_its_actual_restart_day(due, status):
    from src.db import PipelineDatabase

    _run(due, "Older", "failed", at=NOW - timedelta(days=1))
    claim = autopilot.started(due, NOW, "resume")
    autopilot.claimed(due, "Older", claim)
    due.update_run("Older", status)
    db = PipelineDatabase(due.db_path)
    assert today.began_since(db, (NOW - timedelta(minutes=3)).timestamp())
    assert not today.began_since(db, (NOW + timedelta(minutes=3)).timestamp())
    assert db.run_name("Older") in today.video(db, NOW.timestamp()).line
    assert len(today.runs_since(db, (NOW - timedelta(days=2)).timestamp())) == 1
    if status == "producing":
        assert today.making(db, NOW)
        assert autopilot.next_start(db, NOW, lambda: False) == (None, "a run is on record as being made")
    else:
        assert today.made_on(db, NOW) and autopilot.made(db, NOW)


@pytest.mark.parametrize("earlier", [False, True])
def test_documentary_receipts_never_count_as_a_video_for_the_spending_gate(due, earlier):
    import json

    due.create_run("Extra", "02_topic", content_format=config.LONG_RUN)
    due.update_run("Extra", "pending_approval")
    claim = autopilot.started(due, NOW)
    if earlier:
        day = autopilot.day(due, NOW)
        day["starts"][0]["run"] = "Extra"
        due.set_setting(autopilot.LOG, json.dumps(day))
    else:
        autopilot.claimed(due, "Extra", claim)
    assert not autopilot.made(due, NOW)
    assert not today.made_on(due, NOW)
    assert not autopilot.latest_run(due, NOW)


def test_a_documentary_in_the_same_process_cannot_replace_the_reel(due):
    _run(due, "Reel", "cancelled")
    due.create_run("Extra", "01_topic", content_format=config.LONG_RUN)
    claim = autopilot.started(due, NOW, "daily")
    autopilot.claimed(due, "Reel", claim)
    autopilot.claimed(due, "Extra", claim)
    assert autopilot.latest_run(due, NOW)["run_id"] == "Reel"
    assert autopilot.next_start(due, NOW, lambda: False) == (None, "you cancelled today's run")


def test_late_end_cannot_overwrite_another_attempt_or_erase_a_later_day(due):
    before, after = NOW - timedelta(days=1), NOW
    first = autopilot.started(due, before)
    _run(due, "New", "failed")
    current = autopilot.started(due, after, "daily")
    autopilot.claimed(due, "New", current)
    autopilot.ended(due, before, "preflight_failed")
    assert autopilot.latest_run(due, after)["run_id"] == "New"
    autopilot.ended(due, after, "preflight_failed", attempt=first)
    assert not autopilot.day(due, after).get("until")
    autopilot.ended(due, after, "preflight_failed", attempt=current)
    assert autopilot.day(due, after)["until"]


def test_concurrent_log_updates_preserve_every_launch_and_claim(due):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from src.db import PipelineDatabase

    names = ["First", "Next", "Last"]
    for name in names:
        _run(due, name, "failed")
    barrier = Barrier(len(names))
    clients = [PipelineDatabase(due.db_path) for _ in names]

    def claim(index):
        db = clients[index]
        barrier.wait(timeout=10)
        attempt = autopilot.started(db, NOW)
        autopilot.claimed(db, names[index], attempt)
        autopilot.ended(db, NOW, "preflight_failed")
        return attempt

    with ThreadPoolExecutor(max_workers=3) as workers:
        expected = list(workers.map(claim, range(len(names))))
    records = autopilot.day(due, NOW)["starts"]
    assert len(records) == len(names)
    assert {s["run"]: s["attempt"] for s in records} == dict(zip(names, expected, strict=True))


def test_a_run_from_yesterday_and_a_documentary_do_not_cancel_todays_attempt(due):
    _run(due, "Late", "cancelled")
    autopilot.started(due, NOW - timedelta(days=1), "daily", "Late")
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}
    due.create_run("Feature", "02_topic", content_format=config.LONG_RUN)
    due.update_run("Feature", "cancelled")
    autopilot.started(due, NOW, "daily", "Feature")
    assert autopilot.next_start(due, NOW, lambda: False)[0] == {"what": "again"}
