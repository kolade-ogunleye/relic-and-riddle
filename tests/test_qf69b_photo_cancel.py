"""QF-69b: a cancelled Stories or carousel booking never posts, and a cancel the upload has overtaken says so.

cancel_post wrote "cancelled" over a Stories or carousel booking unconditionally, and _post_photos never looked at
the booking again before it uploaded, then wrote its outcome over whatever the booking had become. So a booking the
operator cancelled after the pass read it (a Reel upload earlier in the same pass can take minutes), or while its
frames were being uploaded, was posted, recorded "published", and the operator had been told "⏹ Story booking
cancelled". QF-69 closed this for the Reel; this closes it for every photo path the same way: the poster claims the
booking ("posting") by compare-and-set immediately before the upload, the cancel is one compare-and-set refused once
the claim is taken, and the outcome is written over the claim only. Real coordinator and database, stub publisher.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import posting_view, release
from src.publication_lock import publication_lock


@pytest.fixture(autouse=True)
def _credits_ok(monkeypatch):
    monkeypatch.setattr(release, "story_credit_problems", lambda d: [])


def _booked(db, tmp_path, kind="story", run_id="qf69b"):
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    folder = tmp_path / run_id / ("stories" if kind == "story" else "carousel")
    folder.mkdir(parents=True)
    frame = folder / ("story_01.jpg" if kind == "story" else "slide_01.jpg")
    frame.write_bytes(b"x")
    db.update_run(run_id, "published", master_video_path=tmp_path / run_id / "m.mp4",
                  script_payload={"title": "Kailasa", "caption": "c"})
    due = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    post = db.add_scheduled_post(run_id, kind, due, [str(frame)], status="pending" if kind == "story" else "waiting")
    return run_id, post


def _coordinator(db, publish):
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, True, False
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    c.notices = []
    c._alert = lambda text, **k: c.notices.append(text)
    c._binding_problem = lambda run_id: ""
    c._carousel_request = lambda *a, **k: ("caption", "")
    c.publisher = SimpleNamespace(publish_photos=publish)
    return c


def _status(db, post_id):
    with db._conn() as conn:
        return conn.execute("SELECT status FROM scheduled_posts WHERE id = ?", (post_id,)).fetchone()["status"]


def _read(db, post_id):
    return next(p for p in db.list_scheduled_posts(("pending", "waiting", "failed", "unknown")) if p["id"] == post_id)


POSTED = {"status": "published", "post_urls": {"instagram": "u"}}


@pytest.mark.parametrize("kind", ["story", "carousel"])
def test_a_cancel_before_the_poster_starts_is_never_posted(db, tmp_path, kind):
    """Cancelled as the poster begins its checks (the approved-review check is its first), before anything is
    uploaded: the cancel is accepted and nothing posts. (Cancelled before the pass even read it was already safe.)"""
    run_id, post = _booked(db, tmp_path, kind)
    uploads, replies = [], []
    c = _coordinator(db, lambda *a, **k: uploads.append(a) or POSTED)
    c._binding_problem = lambda run_id: replies.append(c.cancel_post(post)) or ""
    c._post_photos(_read(db, post), db.get_run(run_id), kind)
    assert replies and "booking cancelled" in replies[0]
    assert uploads == [] and _status(db, post) == "cancelled"
    c._binding_problem = lambda run_id: ""
    c._post_due(datetime.now(UTC))   # and a later pass never takes it up again
    assert uploads == [] and _status(db, post) == "cancelled"


@pytest.mark.parametrize("kind", ["story", "carousel"])
def test_a_cancel_during_the_pass_stops_the_upload(db, tmp_path, kind):
    """The pass read the booking, then the operator cancelled it, then the pass reached the upload."""
    run_id, post = _booked(db, tmp_path, kind)
    uploads = []
    c = _coordinator(db, lambda *a, **k: uploads.append(a) or POSTED)
    read = _read(db, post)
    assert "booking cancelled" in c.cancel_post(post)
    assert c._post_photos(read, db.get_run(run_id), kind) == "cancelled"
    assert uploads == [] and _status(db, post) == "cancelled"
    assert c.notices == []   # nothing was posted, so nothing is said to have posted or failed


@pytest.mark.parametrize("kind", ["story", "carousel"])
def test_a_cancel_after_the_upload_began_is_refused_and_says_why(db, tmp_path, kind):
    run_id, post = _booked(db, tmp_path, kind)
    said = {}

    def in_flight(*a, **k):
        said["reply"] = c.cancel_post(post)
        said["during"] = _status(db, post)
        said["screen"] = posting_view.confirm_cancel(db, post)[0]
        return POSTED

    c = _coordinator(db, in_flight)
    c._post_photos(_read(db, post), db.get_run(run_id), kind)
    name = "Stories" if kind == "story" else "carousel"
    assert said["reply"] == posting_view.NOT_CANCELLED_PHOTOS.format(name=name)
    assert said["screen"] == said["reply"]   # the Cancel confirmation answers the same
    assert said["during"] == "posting" and _status(db, post) == "published"
    assert any("posted for" in n for n in c.notices)


def test_through_the_real_pass_a_story_cancelled_in_flight_still_reads_published(db, tmp_path):
    """The Stories a Post now re-timed are posted by the scheduled pass: the same claim covers them there."""
    _run_id, post = _booked(db, tmp_path, "story")
    replies = []
    c = _coordinator(db, lambda *a, **k: replies.append(c.cancel_post(post)) or POSTED)
    c._post_due(datetime.now(UTC))
    assert replies and replies[0].startswith("⏹ Not cancelled") and _status(db, post) == "published"


def test_published_never_overwrites_a_status_the_claim_no_longer_holds(db, tmp_path):
    run_id, post = _booked(db, tmp_path, "story")

    def forced(*a, **k):   # anything that settles the booking behind the poster's back
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET status = 'cancelled' WHERE id = ?", (post,))
        return POSTED

    c = _coordinator(db, forced)
    c._post_photos(_read(db, post), db.get_run(run_id), "story")
    assert _status(db, post) == "cancelled"


def _failed(db, tmp_path, kind="story"):
    run_id, post = _booked(db, tmp_path, kind)
    db.update_scheduled_post(post, "failed", detail={"failed": {"instagram": "x"}, "part": 1})
    return run_id, post


def test_a_second_retry_tap_while_the_first_uploads_is_refused(db, tmp_path):
    _run_id, post = _failed(db, tmp_path)
    calls, said = [], {}

    def flight(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            said["second"] = c.retry_post(post)
            said["cancel"] = c.cancel_post(post)
        return POSTED

    c = _coordinator(db, flight)
    assert "posted" in c.retry_post(post)
    assert len(calls) == 1 and said["second"] == main.RETRY_BUSY
    assert said["cancel"] == "⏹ Not cancelled: its Stories upload has begun or has ended. Posting shows what happened."
    assert _status(db, post) == "published"


def test_a_retry_whose_booking_changed_since_it_was_read_uploads_nothing(db, tmp_path, monkeypatch):
    _run_id, post = _failed(db, tmp_path)
    uploads = []
    c = _coordinator(db, lambda *a, **k: uploads.append(a) or POSTED)
    real = c._photo_claim

    def stale(read, retry=False):   # another tap settled it between the retry's read and its claim
        db.update_scheduled_post(post, "published")
        return real(read, retry=retry)

    monkeypatch.setattr(c, "_photo_claim", stale)
    assert c.retry_post(post) == main.RETRY_BUSY and uploads == []


def test_a_claim_left_by_an_ended_process_is_settled_unknown_never_resent(db, tmp_path):
    _run_id, post = _booked(db, tmp_path, "story")
    db.update_scheduled_post(post, "posting", detail={"claim": {"at": "x", "retry": False}})
    uploads = []
    c = _coordinator(db, lambda *a, **k: uploads.append(a) or POSTED)
    with publication_lock(db.db_path, main.PHOTO_CLAIM_LOCK + str(post)):   # its upload is still under way
        c._post_due(datetime.now(UTC))
    assert _status(db, post) == "posting" and c.notices == []
    c._post_due(datetime.now(UTC))   # its process has ended: the lock is free
    assert _status(db, post) == "unknown" and uploads == []
    assert len(c.notices) == 1 and "Not sure the Stories posted" in c.notices[0] and "Check Facebook and Instagram" in c.notices[0]
    assert c.cancel_post(post) == "⏹ That booking is no longer pending."


def test_an_interrupted_retry_is_never_repeated_blind(db, tmp_path):
    _run_id, post = _failed(db, tmp_path)
    c = _coordinator(db, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("socket closed")))
    with pytest.raises(RuntimeError):
        c.retry_post(post)
    c._recover_photo_claims()
    assert _status(db, post) == "unknown"
    assert c.retry_post(post).startswith("🔁 The last retry's outcome is unknown")


def test_the_release_gate_is_busy_while_a_photo_booking_uploads(db, tmp_path):
    from scripts import release_gate
    _run_id, post = _booked(db, tmp_path, "story")
    db.update_scheduled_post(post, "posting")
    assert "a story post is being uploaded" in release_gate.check(str(db.db_path))


def test_the_cancel_text_fits_one_folded_line_and_names_no_reel():
    for name in ("Stories", "carousel"):
        text = posting_view.NOT_CANCELLED_PHOTOS.format(name=name)
        assert "Reel" not in text and name in text and len(text) <= 100
