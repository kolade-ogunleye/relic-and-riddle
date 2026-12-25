"""What a Reel's carousel and TikTok do when you cancel one, or its Reel fails: the rules rc86 held with a Story as the
example (Stories are retired, 2026-12-24). Nothing reaches a network."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import posting_view
from src.control import audit_action_name
from tests.test_posting_panel import _booked

BY_YOU = {"reason": "cancelled by the operator"}
FAILED_SLOT = {"reason": "the Reel did not post"}
EVERY = ("pending", "waiting", "blocked", "posting", "published", "unknown", "failed", "cancelled", "expired")


@pytest.fixture
def co(db, tmp_path, monkeypatch):
    """An episode booked in a slot: its Reel, its TikTok and its carousel (one slide on disk)."""
    run_id, reel, _slot = _booked(db, tmp_path)
    (tmp_path / run_id / "carousel").mkdir()
    (tmp_path / run_id / "carousel" / "carousel_slide_01.jpg").write_bytes(b"x")
    c = main.PipelineCoordinator(db, schedule_posts=True)
    c._alert = lambda *a, **k: None
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr("src.publisher.UploadPostPublisher.configured", lambda self: True)   # an account set up
    c.run_id, c.reel = run_id, reel
    return c


def _row(c, kind):
    rows = [p for p in c.db.list_scheduled_posts(EVERY, run_id=c.run_id) if p["kind"] == kind]
    assert len(rows) == 1, rows
    return rows[0]


def _cancel_while_the_reel_fails(c, monkeypatch, kind, outcome):
    """Your cancel lands between the pass's list of the Reel's followers and its write over them."""
    db, real, fired = c.db, c.db.list_scheduled_posts, []
    target = _row(c, kind)["id"]

    def racing(statuses=("pending", "waiting"), run_id=None):
        rows = real(statuses, run_id=run_id)
        if statuses == ("pending", "waiting") and run_id == c.run_id and not fired:
            fired.append(c.cancel_post(target))
        return rows
    reel = _row(c, "reel")
    monkeypatch.setattr(db, "list_scheduled_posts", racing)
    if outcome == "failed":
        monkeypatch.setattr(c, "_may_post", lambda run_id: True)
        monkeypatch.setattr(c, "_publish_booking", lambda *a, **k: {"status": "failed",
                                                                    "publish_result": {"error": "x"}})
        c._post_one_due(reel, datetime.fromisoformat(reel["due_at"]))
    else:
        c._unknown_booking(reel, TimeoutError("the upload timed out"))
    monkeypatch.setattr(db, "list_scheduled_posts", real)
    assert fired and "booking cancelled for " in fired[0], fired


@pytest.mark.parametrize("outcome", ["failed", "unknown"])
@pytest.mark.parametrize("kind, other, standing", [("tiktok", "carousel", posting_view.tiktok_standing),
                                                   ("carousel", "tiktok", posting_view.carousel_standing)])
def test_a_cancel_landing_while_the_reel_fails_keeps_its_reason(co, monkeypatch, kind, other, standing, outcome):
    _cancel_while_the_reel_fails(co, monkeypatch, kind, outcome)
    assert (_row(co, kind)["status"], _row(co, kind)["detail"]) == ("cancelled", BY_YOU)
    assert (_row(co, other)["status"], _row(co, other)["detail"]) == ("cancelled", FAILED_SLOT)
    assert standing(co.db, co.run_id) == {"tiktok": "cancelled", "carousel": "settled"}[kind]


@pytest.mark.parametrize("reason, booked", [(BY_YOU, 0), (FAILED_SLOT, 1)])
def test_retry_reel_books_the_carousel_again_unless_you_cancelled_it(co, tmp_path, monkeypatch, reason, booked):
    db = co.db
    db.update_scheduled_post(_row(co, "carousel")["id"], "cancelled", detail=reason)
    db.update_scheduled_post(co.reel, "failed", detail={"error": "HTTP 500"})
    still = tmp_path / co.run_id / "cover.jpg"
    db.update_run(co.run_id, "failed", thumbnail_cover_path=still, thumbnail_grid_path=still)
    db.record_publication(db.get_run(co.run_id)["topic_id"], co.run_id, "upload-post", "failed", {"error": "HTTP 500"})
    asked, _ = posting_view.confirm_action(db, "retryreel", db.run_key(co.run_id))
    co.publisher = SimpleNamespace(
        build_envelope=lambda *a, platforms=None: {"platforms": platforms},
        publish_reel=lambda envelope, dry_run=False: {"status": "published",
                                                      "post_urls": {"facebook": "f", "instagram": "i"}})
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    monkeypatch.setattr(co, "_binding_problem", lambda *a, **k: "")
    said = co.retry_reel(co.run_id)
    assert db.get_run(co.run_id)["status"] == "published", said
    live = [p for p in db.list_scheduled_posts(("waiting",), run_id=co.run_id) if p["kind"] == "carousel"]
    assert len(live) == booked
    assert ("carousel" in asked) == bool(booked), asked                 # the question promises only what it does


def test_book_again_refuses_in_words_and_the_question_says_the_same(co):
    key, first = co.db.run_key(co.run_id), "The Reel must be posted first; its carousel follows it."
    assert co.rebook_followers(co.run_id) == "📱 " + first
    assert first in posting_view.confirm_action(co.db, "rebook", key)[0]
    co.db.update_scheduled_post(co.reel, "published", detail={"posted_at": datetime.now(UTC).isoformat()})
    co.db.update_run(co.run_id, "published")                             # a stale button: the carousel still waits
    assert co.rebook_followers(co.run_id) == "📱 Its carousel is already booked or posted: see Posting."


def test_book_again_says_only_what_it_did_when_nothing_is_left_to_book(co, tmp_path):
    for kind in ("tiktok", "carousel"):
        co.db.update_scheduled_post(_row(co, kind)["id"], "cancelled", detail=BY_YOU)
    co.db.update_run(co.run_id, "published")
    (tmp_path / co.run_id / "carousel" / "carousel_slide_01.jpg").unlink()
    before = co.db.list_scheduled_posts(EVERY, run_id=co.run_id)
    said = co.rebook_followers(co.run_id)
    assert "Booked again" not in said and co.db.list_scheduled_posts(EVERY, run_id=co.run_id) == before


def test_every_pending_follower_has_one_cancel_of_its_own_in_order(co):
    slot = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    ids = {kind: co.db.add_scheduled_post(co.run_id, kind, slot, []) for kind in ("fb_text", "fb_photo")}
    _, buttons = posting_view.posting_episode(co.db, co.run_id)
    flat = [b["callback_data"] for row in buttons for b in row]
    for post_id in (co.reel, _row(co, "tiktok")["id"], *ids.values()):
        assert flat.count(f"cancelask:{post_id}") == 1
    assert flat[0].startswith("postnowask:") and flat[-1] == "cposts:"


def test_the_book_again_audit_name_is_neutral():
    assert audit_action_name("rebook:r1:tok") == "Book missing posts again"
