"""Work by itself (rc98) never decides, books or posts, and never spends without a cap. These come first: everything
else about it may be wrong for a day, these may not."""
import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

import main
from src import autopilot, config

ROOT = Path(__file__).parents[1]
NAMES = ("autopilot", "recovery", "day_worker", "daily_message", "standstill")
MODULES = [p for p in NAMES if (ROOT / "src" / f"{p}.py").exists()]
# every way to a decision on a review, a booking, or an upload
FORBIDDEN = {
    "update_approval_decision", "decide_telegram_review", "record_approval", "reopen_approval", "reset_approval",
    "undo_review_decision", "commit_review_copy", "request_approval", "simulate_publish", "add_scheduled_post",
    "update_scheduled_post", "cancel_reel_bookings", "cancel_photo_booking", "claim_publication",
    "record_publication", "settle_upload_answer", "retry_claim", "schedule_run", "post_due", "post_now", "promote_run",
    "move_post", "retry_post", "retry_reel", "confirm_posted", "publish", "publish_reel", "publish_photos",
    "upload_text", "upload_photos", "upload_video", "run_cycle", "resume_run", "PipelineCoordinator"}
MODULES_FORBIDDEN = {"publisher", "own_time", "review_panel", "short_upload", "fb_text_post", "fb_photo_card", "main",
                     "review_card", "tiktok", "layout_repost"}
WRITES = ("approvals", "scheduled_posts", "publications")


@pytest.mark.parametrize("name", MODULES)
def test_no_way_from_the_new_modules_to_a_decision_a_booking_or_a_post(name):
    tree = ast.parse((ROOT / "src" / f"{name}.py").read_text(encoding="utf-8"))
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    imported = {a.name.rpartition(".")[2] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in n.names} | {str(n.module or "").rpartition(".")[2] for n in ast.walk(tree)
                                     if isinstance(n, ast.ImportFrom)}
    assert not names & FORBIDDEN and not imported & (FORBIDDEN | MODULES_FORBIDDEN)
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef)) and n.body
            and isinstance(n.body[0], ast.Expr)}
    said = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs]
    assert not any("auto-approve" in s or "getattr" in s for s in said)
    for sql in said:   # the records are read, never written
        assert not any(f"{verb} {table}" in " ".join(sql.split()) for verb in ("UPDATE", "INTO", "DELETE FROM")
                       for table in WRITES), sql
    assert "getattr" not in names and "exec" not in names and "eval" not in names


@pytest.mark.parametrize("start", [{"what": "again"}, {"what": "resume", "topic": "t", "resume": "run_t_1"},
                                   {"what": "version", "topic": "t", "version": "run_t_1"}])
def test_no_start_by_itself_carries_an_approval(start, monkeypatch):
    seen = []

    class Proc:
        returncode = 0

        def __init__(self, cmd, **kw):
            seen.append(cmd)
    monkeypatch.setattr(main.subprocess, "Popen", Proc)
    monkeypatch.setattr(main.worker_deadline, "supervise", lambda *a: (None, "", False))
    words = autopilot.arguments(start)
    main.run_in_worker("dual", dry_run=False, schedule_posts=True, **words)
    assert "--auto-approve" not in seen[0] and "--background-polling" in seen[0]
    assert set(words) == {"extra", "resume"}


@pytest.mark.parametrize("key, cap, refused", [("sk-ant-made-up-key-for-this-test", 0, True),
                                               ("sk-ant-made-up-key-for-this-test", 20, False), ("", 0, False)])
def test_a_claude_key_without_a_cap_starts_nothing(db, monkeypatch, key, cap, refused):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", key)
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", cap)
    why = autopilot.money(db, datetime.now(UTC), lambda: False)
    assert ("no monthly limit" in why) is refused and bool(why) is refused


def test_a_day_that_has_cost_its_limit_starts_nothing(db, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "AUTOPILOT_DAY_USD", 8.0)
    now = datetime.now(UTC)
    db.record_media_usage("kling-3.0", "clip", 2.9, run_id="run_x")   # a run's money counts too
    assert autopilot.money(db, now, lambda: False) == ""
    db.record_media_usage("elevenlabs", "voice", 0.2, run_id="run_x")
    assert "limit of $5" in autopilot.money(db, now, lambda: False)   # no video yet today
    monkeypatch.setattr(autopilot, "made", lambda *a: True)
    assert autopilot.money(db, now, lambda: False) == ""
    db.record_media_usage("kling-3.0", "clip", 3)
    assert "limit of $8" in autopilot.money(db, now, lambda: False)


def test_a_topic_without_the_picture_it_asks_about_is_never_started_by_itself(db, monkeypatch):
    # rc97 (asked_pictures): the gate's MISSED; every start by itself asks for a ready topic through for_today
    from src import cadence, topic_intake
    monkeypatch.setattr(topic_intake, "pictures", lambda tid, *a: topic_intake.Intake(topic_intake.MISSED, 12, 9, "x"))
    now = datetime.now(UTC)
    assert not autopilot.ready(db, now) and cadence.ready_topics(db) == (0, 0)
    monkeypatch.setattr(topic_intake, "_record", lambda *a: {})
    monkeypatch.setattr("src.asked_pictures.missed", lambda credits: "no picture shows the bright weapons yet")
    monkeypatch.setattr(topic_intake, "state", lambda *a, **k: topic_intake.Intake(topic_intake.IN))
    assert topic_intake.for_today(db.ranked_topics()) == [] and not autopilot.ready(db, now)


def test_the_test_bot_and_a_dry_run_never_work_by_themselves(db):
    assert autopilot.switched_on(db) and not autopilot.active(db)   # on as installed, live only by the daemon
    db.set_setting(autopilot.LIVE, "1")
    assert autopilot.active(db)
    autopilot.switch(db, False)
    assert not autopilot.active(db)
