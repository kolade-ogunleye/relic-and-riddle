"""A paid topic should show the effect of its Reel on existing carousels while still in the queue."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
import test_qf73_topic_bank as policy

from src import config, control, own_time, queue_page

sensitive_db = policy.sensitive_db
carousel_week = policy.carousel_week


@pytest.fixture
def conflict(carousel_week, monkeypatch):
    db, monday = carousel_week.db, carousel_week.monday
    db.update_scheduled_post(policy._carousel(db, "r2")["id"], "cancelled")
    for name, value in (("CAROUSEL_DAYS", ["thu"]), ("POST_SCHEDULING", True),
                        ("TIMEZONE", "America/Edmonton")):
        monkeypatch.setattr(config, name, value)
    return db, (monday + timedelta(days=2)).replace(hour=21, minute=0, second=0)


def snapshot(db):
    with db._conn() as conn:
        return [[tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in ("topics", "runs", "scheduled_posts", "approvals", "publications", "settings")]


def test_same_loss_as_approval_without_a_master(conflict, tmp_path):
    db, now = conflict
    before = snapshot(db)
    warning = own_time.queue_spacing(db, "1", now)
    assert "Subject 0 carousel would lose its last slot, Thu 09 May" in warning
    assert snapshot(db) == before
    db.update_run("r1", "pending_approval", master_video_path=tmp_path / "m.mp4")
    effect = own_time.approve_effect(db, "r1", now)
    assert effect and effect in warning


def test_shows_moves_and_recomputes_when_the_calendar_changes(conflict, monkeypatch):
    db, now = conflict
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    assert "Subject 0 carousel moves from " in own_time.queue_spacing(db, "1", now)
    db.update_scheduled_post(policy._carousel(db, "r0")["id"], "cancelled")
    assert not own_time.queue_spacing(db, "1", now)


def test_neither_non_sensitive_nor_unscheduled(conflict, monkeypatch):
    db, now = conflict
    assert not own_time.queue_spacing(db, "2", now)
    monkeypatch.setattr(config, "POST_SCHEDULING", False)
    assert not own_time.queue_spacing(db, "1", now)


def test_queue_page_shows_the_cost_before_make(conflict, monkeypatch, tmp_path):
    db, now = conflict
    topic = dict(db.get_topic_by_id("1"), status="queued")
    monkeypatch.setattr(queue_page, "find", lambda *a: (1, topic))
    state = SimpleNamespace(kind="ready", ready=True, pictures_ready=True, have=14, need=9, pending=False, authority="")
    monkeypatch.setattr(control, "intakes", lambda *a, **kw: {"1": state})
    monkeypatch.setattr(control, "render_blocker", lambda *a: "")
    monkeypatch.setattr(queue_page, "_usual", lambda: None)
    forecast = own_time.queue_spacing
    monkeypatch.setattr(own_time, "queue_spacing", lambda db, topic_id: forecast(db, topic_id, now))
    text, rows = queue_page.topic_page(db, tmp_path, "1", None)
    assert "Subject 0 carousel would lose its last slot" in text
    assert "Before rendering" in text
    assert any(b.get("callback_data", "").startswith("v2.make:") for row in rows for b in row)


@pytest.mark.parametrize("plan", [
    {"slot": None, "scheduling_hold": "Wait for confirmation."},
    {"slot": None},
])
def test_no_safe_slot_or_unavailable(conflict, monkeypatch, plan):
    db, now = conflict
    monkeypatch.setattr("src.publishable.schedule", lambda *a, **kw: plan)
    before = snapshot(db)
    line = own_time.queue_spacing(db, "1", now)
    assert plan.get("scheduling_hold", "could not be checked") in line
    assert snapshot(db) == before


def test_failed_preview_is_connection_local(conflict, monkeypatch):
    db, now = conflict
    from src import posting_view
    outlook = posting_view.carousel_outlook

    def read(db, *args, **kwargs):
        if db.get_run("queue-spacing-preview"):
            raise ValueError("calendar changed")
        return outlook(db, *args, **kwargs)

    before = snapshot(db)
    monkeypatch.setattr(posting_view, "carousel_outlook", read)
    with pytest.raises(ValueError, match="calendar changed"):
        own_time.queue_spacing(db, "1", now)
    assert snapshot(db) == before
    assert not db.get_run("queue-spacing-preview")
