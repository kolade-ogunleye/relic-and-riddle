"""A separate Facebook appointment never takes away the reviewer's immediate Undo."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src import config, notifications, review_card, review_panel, telegram_state, voice_licence


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo", "carousel", "fb_photo_archive"])
@pytest.mark.parametrize("state", ["posting", "blocked", "published", "unknown"])
def test_an_independent_post_keeps_the_visible_approval_undo(db, monkeypatch, kind, state):
    run, topic = "separate_review", "01_topic"
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 5)
    monkeypatch.setattr(voice_licence, "gate_on", lambda: False)
    db.create_run(run, topic)
    db.update_run(run, "pending_approval")
    revision = db.record_approval(run, topic, 902)
    assert db.update_approval_decision(run, "approved", "reviewer")
    due = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    post = db.add_scheduled_post(run, kind, due, [], status=state)
    if state in ("published", "unknown"):
        db.record_publication(topic, run, f"upload-post:{kind}", state, {})

    notifications.ensure(db)
    telegram_state.initialize(db)
    panel = review_panel.ReviewPanel(SimpleNamespace(db=db, _undo_refusal=lambda *a: "not available"))
    monkeypatch.setattr(panel, "_kick", lambda: None)
    monkeypatch.setattr(panel, "view", lambda: {})
    monkeypatch.setattr(review_card, "decision", lambda *args: "")
    card = SimpleNamespace(run_id=run, key=db.run_key(run), posted={})
    _, _, rows = panel._main({"run": run, "video": True}, card)
    visible = rows[0][0]["callback_data"] == f"{review_panel.UNDO}:{card.key}"
    assert visible == (kind in ("fb_text", "fb_photo"))
    panel._undo_decided({}, run, f"{revision:x}", panel.clock(), None)
    assert db.get_approval(run)["decision"] == ("pending" if visible else "approved")
    assert [p["id"] for p in db.list_scheduled_posts((state,), run_id=run)] == [post]
    assert db.get_approval(run)["revision"] == revision + int(visible)
