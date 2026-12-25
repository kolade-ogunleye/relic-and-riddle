"""QF-69b follow-ups (REVIEW-qf69b findings 1-4): a booking being uploaded ("posting") is booked, everywhere it counts.

1. db.undo_review_decision refused an Undo while a booking was pending, waiting, blocked, published or unknown, but
   not "posting", the other "already booked" status.
2. The status card's upcoming list, the dashboard's Posting line and the typed /posts retry N left a "posting" booking
   out: the summaries dropped it for the length of its upload, and a typed retry answered "nothing to retry" rather
   than the honest RETRY_BUSY.
3-4. The recovery notice said "stories" (everywhere else "Stories") and "please check" without saying where.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_ui02_receipt_and_v2_card import answers, tap, v2_review

import main
from src.control import dashboard_text_and_buttons, make_command_handler, status_text
from src.publication_lock import PHOTO_CLAIM_LOCK, publication_lock


def _carousel(db, run_id, status, tmp_path):
    due = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    slide = tmp_path / f"{run_id}_slide_01.jpg"
    slide.write_bytes(b"x")
    post = db.add_scheduled_post(run_id, "carousel", due, [str(slide)])
    db.update_scheduled_post(post, status, detail={"claim": {"at": "x", "retry": False}} if status == "posting" else {})
    return post


@pytest.mark.parametrize("status, undone", [("posting", False), ("cancelled", True)])
def test_an_undo_is_refused_while_a_booking_is_being_posted(db, tmp_path, monkeypatch, status, undone):
    bot, calls, key = v2_review(db, tmp_path, monkeypatch)
    assert bot._handle_callback(tap(f"approve:{key}")) == "approved"
    bot.drain()
    _carousel(db, "v2u", status, tmp_path)
    calls.clear()
    result = bot._handle_callback(tap(f"undoappr:{key}", qid="u"))
    assert (result == "undone") is undone
    assert db.get_approval("v2u")["decision"] == ("pending" if undone else "approved")
    if not undone:
        assert answers(calls)[0].startswith("Too late to undo")


def _published_run(db, tmp_path, run_id="ops1"):
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    db.update_run(run_id, "published", master_video_path=tmp_path / "m.mp4", script_payload={"title": "Kailasa"})
    return run_id


def test_the_status_card_lists_a_booking_being_posted(db, tmp_path):
    run_id = _published_run(db, tmp_path)
    _carousel(db, run_id, "posting", tmp_path)
    text = status_text(db, None)
    assert "Upcoming posts:" in text and "Carousel posting now" in text


def test_the_dashboard_counts_a_booking_being_posted(db, tmp_path):
    run_id = _published_run(db, tmp_path)
    _carousel(db, run_id, "posting", tmp_path)
    text, _ = dashboard_text_and_buttons(db, assets_dir=tmp_path)
    line = next(ln for ln in text.splitlines() if ln.startswith("🗓 Posting:"))
    assert "1 carousel" in line and "nothing waiting" not in line


def test_a_typed_retry_of_a_booking_being_posted_says_it_is_busy(db, tmp_path):
    run_id = _published_run(db, tmp_path)
    post = _carousel(db, run_id, "posting", tmp_path)
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    h = make_command_handler(db, lambda: None, lambda: "", run_actions={"retrypost": c.retry_post})
    from src.posting_view import episode_by_number
    number = next(str(n) for n in range(1, 10) if episode_by_number(db, str(n)) == run_id)
    text = h("postsdo", f"retry {number}")
    text = text[0] if isinstance(text, tuple) else text
    # QF-167: the typed retry asks first; for a booking being posted it offers nothing and says why
    assert "being posted or retried now" in text and "Nothing to retry" not in text and "Yes" not in text
    assert db.list_scheduled_posts(("posting",))[0]["id"] == post


def test_the_recovery_notice_names_the_post_and_where_to_check(db, tmp_path):
    run_id = _published_run(db, tmp_path)
    post = _carousel(db, run_id, "posting", tmp_path)
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.notices = db, []
    c._alert = lambda text, **k: c.notices.append(text)
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    with publication_lock(db.db_path, PHOTO_CLAIM_LOCK + str(post)):
        c._recover_photo_claims()   # still uploading: left alone
    assert c.notices == []
    c._recover_photo_claims()
    assert len(c.notices) == 1
    assert "Not sure the carousel posted" in c.notices[0] and "Check Facebook and Instagram" in c.notices[0]
