"""Pausing automatic work preserves booked posts and the operator's one-off requests."""
from datetime import UTC, datetime

import pytest

from src import autopilot, control, day_worker, idea_pool, telegram_ui, today


@pytest.mark.parametrize("count", [1, 3])
@pytest.mark.parametrize("action", ["drain", "resume", "replace", "stale_job", "explicit"])
def test_a_parked_batch_expires_without_removing_the_manual_requests(db, count, action):
    import json
    from datetime import timedelta

    import main
    from src.db import PipelineDatabase

    db.set_setting(control.MAKING_PAUSED_KEY, "true")
    before = {"content_format": "reel", "extra": None, "resume": "first"}
    after = {"content_format": "reel", "extra": None, "resume": "second"}
    control.queue_manual_run(db, before)
    db.set_setting(control.BATCH_REMAINING_KEY, str(count - 1))
    db.set_setting(control.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    control.queue_manual_run(db, {"batch": True, "content_format": "reel"})
    control.queue_manual_run(db, after)
    parked = json.loads(db.get_setting(control.MANUAL_QUEUE_KEY))[1]
    assert control.startable_manual_run(db) == before
    assert control.batch_waits(db)
    db.set_setting(control.BATCH_STARTED_KEY, (datetime.now(UTC) - timedelta(hours=25)).isoformat())
    db = PipelineDatabase(db.db_path)
    calls = []
    if action == "explicit":
        assert control.end_expired_batch(db, lambda *a, **k: calls.append(a)) == count
        assert len(calls) == 1 and f"{count} episode" in calls[0][0]
    elif action == "replace":
        db.set_setting(control.MAKING_PAUSED_KEY, "false")
        main.reserve_batch(db, 2, lambda: calls.append("started") or "started", lambda: None)
        assert calls == ["started"]
    elif action == "stale_job":
        assert not control.remove_manual_run(db, parked)
    elif action == "resume":
        db.set_setting(control.MAKING_PAUSED_KEY, "false")
    assert control.startable_manual_run(db) == before
    assert json.loads(db.get_setting(control.MANUAL_QUEUE_KEY)) == [before, after]
    assert db.get_setting(control.BATCH_REMAINING_KEY) == ("1" if action == "replace" else "0")
    assert not control.end_expired_batch(db, pytest.fail)
    assert control.remove_manual_run(db, before)
    assert control.startable_manual_run(db) == after


def test_the_parked_last_episode_still_owns_its_batch_while_it_is_valid(db):
    import main

    db.set_setting(control.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    db.set_setting(control.BATCH_REMAINING_KEY, "0")
    control.queue_manual_run(db, {"batch": True, "content_format": "reel"})
    called = []
    outcome = main.reserve_batch(db, 4, lambda: called.append(1) or "started", lambda: None)
    assert not called and not outcome.done
    episode = control.startable_manual_run(db)
    assert episode["batch"] and control.remove_manual_run(db, episode)
    assert not control.startable_manual_run(db)


@pytest.mark.parametrize("mode", [control.MAKING_PAUSED_KEY, control.PAUSED_KEY])
def test_a_pause_between_fact_sheets_leaves_the_remaining_topics_for_later(db, monkeypatch, mode):
    import main
    from src import fact_sheet, notifications, topic_intake

    jobs = list(db.list_all_topics())[:3]
    made = []

    def work(topic):
        made.append(topic["id"])
        db.set_setting(mode, "true")

    monkeypatch.setattr(main, "prebuild_candidates", lambda *a, **k: jobs)
    monkeypatch.setattr(topic_intake, "state", lambda *a: topic_intake.Intake(topic_intake.IN))
    monkeypatch.setattr(fact_sheet, "research_hold", lambda: None)
    monkeypatch.setattr(fact_sheet, "load", lambda *a: None)
    monkeypatch.setattr(fact_sheet, "rebuild_refused_recently", lambda *a: False)
    monkeypatch.setattr(fact_sheet, "build", work)
    monkeypatch.setattr(notifications, "resolve", lambda *a: None)
    assert main.prebuild_sheets(db, None) == 1
    assert made == [jobs[0]["id"]]


@pytest.mark.parametrize("stage", ["slots", "second_check", "between", "standby"])
@pytest.mark.parametrize("mode", [control.MAKING_PAUSED_KEY, control.PAUSED_KEY])
def test_due_posting_obeys_a_pause_arriving_inside_the_scheduler_pass(db, monkeypatch, mode, stage):
    from datetime import timedelta

    import main

    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    now = datetime.now(UTC).replace(microsecond=0)
    posts, sent, carousels = [], [], []
    for i, delta in enumerate([-2, -1, 30]):
        run = f"scheduled_{i}"
        db.create_run(run, f"0{i+1}_topic")
        db.update_run(run, "scheduled")
        posts.append(db.add_scheduled_post(run, "reel", (now + timedelta(minutes=delta)).isoformat(), []))

    def press(where):
        if stage == where:
            db.set_setting(mode, "true")

    def publish(booking, run_id, **kw):
        sent.append(booking)
        press("between")
        return {"status": "published"}

    monkeypatch.setattr(c, "_ask_for_slots", lambda *a: press("slots"))
    monkeypatch.setattr(c, "_may_post", lambda *a: True)
    monkeypatch.setattr(c, "_need_second_check", lambda *a: press("second_check"))
    monkeypatch.setattr(c, "_publish_booking", publish)
    monkeypatch.setattr(c, "_facebook_galleries", lambda *a: None)
    monkeypatch.setattr(c, "_recover_photo_claims", lambda: None)
    monkeypatch.setattr(c, "_close_held_item", lambda *a: None)
    monkeypatch.setattr(c, "_post_carousel_if_due", lambda *a: carousels.append(True))
    monkeypatch.setattr(main, "release_hold_path", lambda: None)
    press("standby")
    c.post_due(now)
    count = 2 if mode == control.MAKING_PAUSED_KEY else int(stage == "between")
    expected = posts[:count]
    assert sent == expected
    assert carousels == ([True] if mode == control.MAKING_PAUSED_KEY else [])
    assert {p["id"] for p in db.list_scheduled_posts(("pending",))} == set(posts[count:])


@pytest.mark.parametrize("kind", ["reel", "fb_gallery", "fb_photo", "fb_text", "tiktok", "carousel"])
@pytest.mark.parametrize("where", ["inside_lock", "before_transaction"])
@pytest.mark.parametrize("mode", [control.PAUSED_KEY, control.MAKING_PAUSED_KEY])
def test_a_pause_before_the_actual_claim_keeps_the_appointment(db, monkeypatch, kind, where, mode):
    from datetime import timedelta
    from functools import wraps

    import main
    from src.db import PipelineDatabase

    now = datetime.now(UTC).replace(microsecond=0)
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    second = PipelineDatabase(db.db_path)
    run, topic = "finished_video", "01_topic"
    db.create_run(run, topic)
    status = "scheduled" if kind == "reel" else "published"
    db.update_run(run, status)
    state = "waiting" if kind == "carousel" else "pending"
    booking = db.add_scheduled_post(run, kind, (now - timedelta(minutes=1)).isoformat(), [], status=state)
    sent, pressed = [], []

    def press(stage):
        if where == stage:
            pressed.append(stage)
            second.set_setting(mode, "true")

    method = "claim_publication" if kind == "reel" else "update_scheduled_post"
    claim = getattr(db, method)

    @wraps(claim)
    def race(*args, **kw):
        press("before_transaction")
        return claim(*args, **kw)

    def reel(*args, **kwargs):
        press("inside_lock")
        if db.claim_publication(run, **c._claim_with(run, False)):
            sent.append(booking)
        return {"status": "published"}

    def photo(post, *args, **kwargs):
        press("inside_lock")
        with c._photo_claim(post) as granted:
            if granted:
                sent.append(post["id"])

    monkeypatch.setattr(main, "release_hold_path", lambda: None)
    monkeypatch.setattr(c, "_ask_for_slots", lambda *a: None)
    monkeypatch.setattr(c, "_may_post", lambda *a: True)
    monkeypatch.setattr(c, "_need_second_check", lambda *a: None)
    monkeypatch.setattr(c, "_publish_run_locked", reel)
    monkeypatch.setattr(c, "_facebook_galleries", lambda *a: None)
    monkeypatch.setattr(c, "_recover_photo_claims", lambda: None)
    monkeypatch.setattr(c, "_close_held_item", lambda *a: None)
    monkeypatch.setattr(c, "_post_carousel_if_due", lambda t: photo(db.list_scheduled_posts(("waiting",))[0])
                        if kind == "carousel" else None)
    monkeypatch.setattr(c, "_post_fb_text", photo)
    monkeypatch.setattr(c, "_post_tiktok", photo)
    monkeypatch.setattr(c, "_post_gallery", photo)
    monkeypatch.setattr(c, "_hold_booking", lambda *a: pytest.fail("A pause is not a booking failure"))
    monkeypatch.setattr(db, method, race)
    c.post_due(now)
    assert pressed == [where]
    assert sent == ([] if mode == control.PAUSED_KEY else [booking])
    if mode == control.PAUSED_KEY:
        assert db.get_run(run)["status"] == status
        assert [p["id"] for p in db.list_scheduled_posts((state,))] == [booking]
        # No leaked scheduler state: an explicit action still has its own checks.
        if kind == "reel":
            assert db.claim_publication(run, **c._claim_with(run, False))
        else:
            with c._photo_claim(db.list_scheduled_posts((state,))[0], retry=True) as granted:
                assert granted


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
