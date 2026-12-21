"""rc86: a Stories booking can be cancelled alone, and stays cancelled.

Production, 2026-12-21: the operator approved an episode and wanted only its Stories withdrawn. The episode's Posting
page offered "⏹ Cancel Stories booking" only for a booking whose time could not be read, so a healthy one had no cancel
of its own (the Reel's cancel takes the Stories and the carousel with it). And a cancel of the Stories alone would not
have stayed: every path that books a Reel's followers again (a new booking of the Reel, Post now, Retry Reel, Rebook,
a held Reel booked again) booked them again. Now the button is there for every pending Stories booking, and one rule
(posting_view.stories_standing, as the TikTok's tiktok_standing) is read by each of those paths: Stories cancelled
alone are not booked again and the receipt says so once; Stories cancelled with their Reel or by a failed slot are
booked again as before. Nothing reaches a network: the upload, the release checks and the vendor are stubbed.
"""
import html
from datetime import UTC, datetime, timedelta

import pytest

import main
from src import config, posting_view

RUN = "r1"
LINE = "📱 Stories: not booked (you cancelled it)"
BUTTON = "⏹ Cancel Stories booking"
EVERY = ("pending", "waiting", "blocked", "posting", "published", "unknown", "failed", "cancelled", "expired")
FAILED_SLOT = "the Reel did not post"
WITH_REEL = "cancelled with its Reel"


def _rows(db, kind, statuses=EVERY):
    return [p for p in db.list_scheduled_posts(statuses, run_id=RUN) if p["kind"] == kind]


def _flat(buttons):
    return [b for row in buttons for b in row]


# ------------------------------------------------------------------ the page: its button
@pytest.fixture
def episode(db, tmp_path):
    """A booked episode as Posting reads it: its Reel in two days, its Stories after it, its carousel waiting."""
    db.create_run(RUN, "01_topic")
    (tmp_path / RUN).mkdir()
    db.update_run(RUN, "scheduled", master_video_path=tmp_path / RUN / "m.mp4", script_payload={"title": "Kailasa"})
    slot = datetime.now(UTC) + timedelta(days=2)
    reel = db.add_scheduled_post(RUN, "reel", slot.isoformat(), [])
    story = db.add_scheduled_post(RUN, "story", (slot + timedelta(minutes=45)).isoformat(), ["s1.jpg"])
    carousel = db.add_scheduled_post(RUN, "carousel", None, ["c1.jpg"], status="waiting")
    return db, reel, story, carousel


def test_a_a_healthy_stories_booking_has_its_own_cancel_and_the_reel_keeps_its_one(episode):
    db, reel, story, _ = episode
    _, buttons = posting_view.posting_episode(db, RUN)
    flat = _flat(buttons)
    assert [b["callback_data"] for b in flat if b["text"] == BUTTON] == [f"cancelask:{story}"]
    assert [b["callback_data"] for b in flat if b["text"] == "⏹ Cancel booking"] == [f"cancelask:{reel}"]
    assert [b["callback_data"] for b in flat].count(f"cancelask:{story}") == 1
    assert all(len(b["text"]) <= 28 for b in flat)
    # the Reel's own actions first, as before; then the Stories' cancel, on a row of its own
    assert [b["callback_data"].split(":")[0] for row in buttons for b in row] == [
        "postnowask", "movepost", "cancelask", "cancelask", "cposts"]
    assert [b["text"] for b in buttons[2]] == [BUTTON]


@pytest.mark.parametrize("due", ["not-a-date", None, "9999-12-31T23:00:00+00:00"])
def test_b_a_stories_booking_with_an_unreadable_time_still_has_one_cancel_not_two(episode, due):
    db, _, story, _ = episode
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET due_at=? WHERE id=?", (due, story))
    _, buttons = posting_view.posting_episode(db, RUN)
    assert [b["callback_data"] for b in _flat(buttons) if b["text"] == BUTTON] == [f"cancelask:{story}"]
    assert [b["callback_data"] for b in _flat(buttons)].count(f"cancelask:{story}") == 1


@pytest.mark.parametrize("status", ["posting", "published", "cancelled", "failed"])
def test_c_stories_that_can_no_longer_be_cancelled_alone_have_no_cancel(episode, status):
    db, _, story, _ = episode
    db.update_scheduled_post(story, status)
    _, buttons = posting_view.posting_episode(db, RUN)
    assert BUTTON not in [b["text"] for b in _flat(buttons)]
    assert f"cancelask:{story}" not in [b["callback_data"] for b in _flat(buttons)]


def test_the_other_posts_buttons_keep_their_order_beside_the_stories_cancel(episode, monkeypatch):
    """The page with a TikTok, a Facebook text post and a photo card: with the Stories' cancel taken out, the buttons
    are the ones the page shows once the Stories can no longer be cancelled, in the same order."""
    db, _, story, _ = episode
    slot = datetime.now(UTC) + timedelta(days=2, hours=2)
    for kind in ("tiktok", "fb_text", "fb_photo"):
        db.add_scheduled_post(RUN, kind, slot.isoformat(), [])
    _, buttons = posting_view.posting_episode(db, RUN)
    shown = [(b["text"], b["callback_data"]) for b in _flat(buttons)]
    assert shown.count((BUTTON, f"cancelask:{story}")) == 1
    assert {"⏹ Cancel TikTok"} <= {text for text, _ in shown}
    assert sum(data.startswith("cancelask:") for _, data in shown) == 5   # Reel, Stories, TikTok, text post, card
    db.update_scheduled_post(story, "published")
    _, after = posting_view.posting_episode(db, RUN)
    assert [x for x in shown if x[0] != BUTTON] == [(b["text"], b["callback_data"]) for b in _flat(after)]


# ------------------------------------------------------------------ the rule
def test_the_rule_reads_cancelled_only_for_stories_cancelled_alone_with_none_live(episode):
    db, _, story, _ = episode
    assert posting_view.stories_standing(db, RUN) == "live"
    for reason in (FAILED_SLOT, WITH_REEL, "replaced by a new version"):
        db.update_scheduled_post(story, "cancelled", detail={"reason": reason})
        assert posting_view.stories_standing(db, RUN) is None, reason
    db.update_scheduled_post(story, "cancelled", detail={"reason": "cancelled by the operator"})
    assert posting_view.stories_standing(db, RUN) == "cancelled"
    assert posting_view.stories_standing(db, "another_run") is None
    for status in ("pending", "posting", "published", "unknown"):   # one booked since stands: nothing is cancelled
        later = db.add_scheduled_post(RUN, "story", None, ["s1.jpg"], status=status)
        assert posting_view.stories_standing(db, RUN) == "live", status
        db.update_scheduled_post(later, "cancelled", detail={"reason": FAILED_SLOT})
    assert posting_view.stories_standing(db, RUN) == "cancelled"


# ------------------------------------------------------------------ the coordinator: cancelled alone, and it stays
@pytest.fixture
def co(db, tmp_path, curated_payload, monkeypatch):
    """The real coordinator on an offline run with two Story frames and a drawn carousel; its release checks pass."""
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    monkeypatch.setattr(config, "TIKTOK_POSTS", False)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    c = main.PipelineCoordinator(db, schedule_posts=True)
    run_dir = tmp_path / RUN
    (run_dir / "stories").mkdir(parents=True)
    (run_dir / "carousel").mkdir()
    for name in ("story_01_hook.jpg", "story_02_reveal.jpg"):
        (run_dir / "stories" / name).write_bytes(b"x")
    for n in range(1, 4):
        (run_dir / "carousel" / f"carousel_slide_{n:02d}.jpg").write_bytes(b"x")
    (run_dir / "m.mp4").write_bytes(b"0")
    from run_ledgers import write_ledger
    write_ledger(run_dir)
    curated_payload.update(topic_id="01_topic", human_reviewed=True)
    db.create_run(RUN, "01_topic")
    db.update_run(RUN, "pending_approval", script_payload=curated_payload, master_video_path=run_dir / "m.mp4",
                  thumbnail_cover_path=run_dir / "m.mp4", thumbnail_grid_path=run_dir / "m.mp4")
    c.alerts = []
    c._alert = lambda text, buttons=None, **k: c.alerts.append(text)
    c.telegram_bot.stamp_review_outcome = lambda run_id, text: c.alerts.append(text) or True
    monkeypatch.setattr(c, "_require_release", lambda *a, **k: {"status": "pass"})
    return c


def _book(co):
    """Approve books it: the Reel in its slot, its Stories after it, its carousel waiting."""
    co.schedule_run(RUN)
    ids = {kind: _rows(co.db, kind)[0]["id"] for kind in ("reel", "story", "carousel")}
    assert [_rows(co.db, k)[0]["status"] for k in ("reel", "story", "carousel")] == ["pending", "pending", "waiting"]
    return ids


def _withdraw(co, ids, how):
    """The Stories off: cancelled alone by the operator (the real handler), or with the reason another path writes."""
    if how == "alone":
        assert co.cancel_post(ids["story"]).startswith("⏹ Stories booking cancelled for ")
    else:
        co.db.update_scheduled_post(ids["story"], "cancelled", detail={"reason": how})


def test_d_cancelling_the_stories_alone_leaves_the_reel_the_carousel_and_the_run_as_they_were(co):
    ids = _book(co)
    db = co.db
    before = (_rows(db, "reel"), _rows(db, "carousel"), db.get_run(RUN)["status"])
    # the page's button, the confirmation it opens, its Yes: the existing question and handler
    _, buttons = posting_view.posting_episode(db, RUN)
    ask = next(b["callback_data"] for b in _flat(buttons) if b["text"] == BUTTON)
    assert ask == f"cancelask:{ids['story']}"
    question, answers = posting_view.confirm_cancel(db, ids["story"])
    assert "Only this Stories booking is cancelled." in question
    assert _flat(answers)[0]["callback_data"] == f"cancelpost:{ids['story']}"
    said = co.cancel_post(ids["story"])
    assert said.startswith("⏹ Stories booking cancelled for "), said
    story = _rows(db, "story")
    assert [(p["status"], p["detail"]) for p in story] == [("cancelled", {"reason": "cancelled by the operator"})]
    assert (_rows(db, "reel"), _rows(db, "carousel"), db.get_run(RUN)["status"]) == before   # every column
    assert before[2] == "scheduled"
    assert co.cancel_post(ids["story"]) == "⏹ That booking is no longer pending."            # a replayed Yes
    _, buttons = posting_view.posting_episode(db, RUN)
    assert BUTTON not in [b["text"] for b in _flat(buttons)]
    assert [b["text"] for b in _flat(buttons)].count("⏹ Cancel booking") == 1


# Each path that books a Reel's Stories (again), driven from its own entry point. Each returns its reply; what the
# operator is told is the reply and whatever it sent meanwhile (a booking stamps its receipt on the review card).
def _told(co, reply):
    return "\n".join([reply, *co.alerts])


def _new_booking(co, ids, how, monkeypatch):
    """Cancel Reel, then Post for real again: a new booking of the Reel books its followers (schedule_run)."""
    assert "Booking cancelled" in co.cancel_post(ids["reel"])
    assert co.db.get_run(RUN)["status"] == "simulated"
    co.alerts.clear()
    reply = co.promote_run(RUN)
    assert "is booked for real posting" in reply, reply
    return reply


def _post_now_unbooked(co, ids, how, monkeypatch):
    """Cancel Reel, then Post now: the Reel goes out and its followers are booked after it (promote_run)."""
    assert "Booking cancelled" in co.cancel_post(ids["reel"])
    monkeypatch.setattr(co, "publish_run", lambda run_id, dry_run=False, previous_status="queued": {
        "status": "published"})
    co.alerts.clear()
    reply = co.post_now(RUN)
    assert "is posted" in reply, reply
    return reply


def _rebook(co, ids, how, monkeypatch):
    """The Reel posted, its carousel off too: 📱 Rebook missing posts (rebook_followers)."""
    db = co.db
    db.update_scheduled_post(ids["reel"], "published", detail={"posted_at": datetime.now(UTC).isoformat()})
    db.update_scheduled_post(ids["carousel"], "cancelled", detail={"reason": FAILED_SLOT})
    db.update_run(RUN, "published")
    co.alerts.clear()
    reply = co.rebook_followers(RUN)
    assert reply.startswith("📱 Booked again:"), reply
    return reply


def _retry(co, ids, how, monkeypatch):
    """The Reel's slot failed (its followers cancelled with it), then 🔁 Retry Reel posts it (_retry_reel_locked)."""
    db = co.db
    db.update_scheduled_post(ids["reel"], "failed", detail={"error": "the vendor refused it"})
    db.update_scheduled_post(ids["carousel"], "cancelled", detail={"reason": FAILED_SLOT})
    db.update_run(RUN, "failed")
    monkeypatch.setattr(co, "_reel_failed_platforms", lambda run_id: (["instagram"], 0))
    monkeypatch.setattr(co, "_facebook_finishing", lambda run_id: None)
    monkeypatch.setattr(co, "_receipt_settled", lambda run_id: None)
    monkeypatch.setattr(co.publisher, "build_envelope", lambda *a, **k: {})
    monkeypatch.setattr(co.publisher, "publish_reel", lambda envelope, dry_run=False: {"status": "published"})
    co.alerts.clear()
    reply = co._retry_reel_locked(RUN)
    assert "posted" in reply and reply.startswith("🔁 Reel re-sent"), reply
    return reply


def _book_held_again(co, ids, how, monkeypatch):
    """The Reel held at its slot, then ⏭ Book again: its Stories are booked again with it (_rebook_stories)."""
    db = co.db
    db.update_scheduled_post(ids["reel"], "blocked", detail={"reasons": ["Not posted: held at its slot."]})
    monkeypatch.setattr(co, "_rebook_problem", lambda post: "")
    co.alerts.clear()
    reply = co.move_post(ids["reel"])
    assert "booked again for" in reply, reply
    return reply


PATHS = {"a new booking of the Reel": _new_booking, "Post now, not booked": _post_now_unbooked,
         "Rebook missing posts": _rebook, "Retry Reel": _retry, "a held Reel booked again": _book_held_again}


@pytest.mark.parametrize("path", PATHS)
def test_e_stories_cancelled_alone_are_not_booked_again_and_it_is_said_once(co, monkeypatch, path):
    ids = _book(co)
    if path == "a held Reel booked again":   # cancelled alone while its Reel was held
        co.db.update_scheduled_post(ids["reel"], "blocked", detail={"reasons": ["Not posted: held at its slot."]})
    _withdraw(co, ids, "alone")
    before = _rows(co.db, "story")
    told = _told(co, PATHS[path](co, ids, "alone", monkeypatch))
    assert _rows(co.db, "story") == before and len(before) == 1          # 0 Stories rows added, the one untouched
    assert before[0]["detail"] == {"reason": "cancelled by the operator"}
    assert told.count(LINE) == 1, told                                    # said once
    assert "Story frames" not in told and "Stories after it" not in told and "Stories follow" not in told
    if path != "a held Reel booked again":   # its carousel is booked as before (a held Reel's was never cancelled)
        assert "🖼 Carousel: " in told
        assert [p["status"] for p in _rows(co.db, "carousel", ("waiting",))] == ["waiting"]


KEPT = [("a new booking of the Reel", WITH_REEL), ("Post now, not booked", WITH_REEL),
        ("Rebook missing posts", FAILED_SLOT), ("Rebook missing posts", WITH_REEL),
        ("Retry Reel", FAILED_SLOT), ("a held Reel booked again", FAILED_SLOT)]


@pytest.mark.parametrize("path,how", KEPT)
def test_f_stories_cancelled_with_their_reel_or_a_failed_slot_are_booked_again(co, monkeypatch, path, how):
    ids = _book(co)
    if how == FAILED_SLOT or path == "Rebook missing posts":   # written as the failed slot (or the Reel's cancel) does
        _withdraw(co, ids, how)
    told = _told(co, PATHS[path](co, ids, how, monkeypatch))   # the two Cancel Reel paths cancel them with the Reel
    cancelled = _rows(co.db, "story", ("cancelled",))
    assert [p["detail"]["reason"] for p in cancelled] == [how]
    booked = _rows(co.db, "story", ("pending",))
    assert len(booked) == 1 and len(booked[0]["files"]) == 2
    assert LINE not in told and told.count("📱 2 Story frames: ") == 1
    if path == "a new booking of the Reel":
        assert "Stories after it, the carousel in its next slot" in told   # its reply, as before


def test_post_now_on_a_booked_reel_does_not_say_the_cancelled_stories_follow(co, monkeypatch):
    """Post now on a Reel still in its slot books nothing new: it re-times what is booked. Its reply said "its Stories
    follow in 45 minutes" whatever was booked."""
    ids = _book(co)
    _withdraw(co, ids, "alone")
    before = _rows(co.db, "story")
    monkeypatch.setattr(co, "_publish_booking", lambda booking, run_id, **kw: {"status": "published",
                                                                              "publish_result": {}})
    reply = co.post_now(RUN)
    assert "is posted; its Stories are not booked (you cancelled it)" in reply, reply
    assert "Stories follow" not in reply and _rows(co.db, "story") == before


def test_post_now_on_a_booked_reel_still_says_its_booked_stories_follow(co, monkeypatch):
    ids = _book(co)
    monkeypatch.setattr(co, "_publish_booking", lambda booking, run_id, **kw: {"status": "published",
                                                                              "publish_result": {}})
    reply = co.post_now(RUN)
    assert f"is posted; its Stories follow in {config.STORY_DELAY_MINUTES} minutes" in reply, reply
    assert [p["id"] for p in _rows(co.db, "story", ("pending",))] == [ids["story"]]


def test_a_posting_confirmation_does_not_promise_stories_cancelled_alone(co, monkeypatch):
    """Cancel Reel after the Stories' own cancel, then Post for real or Post now: the question names what its Yes
    books (posting_view._post_now_followers), so not the Stories; cancelled with the Reel, they are named."""
    from src import publisher
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)
    ids = _book(co)
    run = co.db.get_run(RUN)
    co.cancel_post(ids["reel"])
    assert posting_view._post_now_followers(co.db, RUN, co.db.get_run(RUN)) == {"story", "carousel"}
    co.db.update_scheduled_post(ids["story"], "cancelled", detail={"reason": "cancelled by the operator"})
    assert posting_view._post_now_followers(co.db, RUN, co.db.get_run(RUN)) == {"carousel"}
    assert run["status"] == "scheduled" and co.db.get_run(RUN)["status"] == "simulated"


# ------------------------------------------------------------------ fix round 1 (independent review R-C1, R-C2, R-C4)
# The Rebook and Retry Reel questions promised Stories cancelled alone ("Its Stories are booked for ...", "its Stories
# and carousel are booked again after it"); the episode page advised Rebook on their row and named them in the Reel's
# line; the Reel's cancel question said they were cancelled with it; the Rebook reply said "Booked again:" when
# nothing was; and a Reel failing at its slot wrote "the Reel did not post" over a cancel landing between the pass's
# list and its write, so Retry Reel booked them again. Each surface now reads stories_standing; when the Stories were
# not cancelled alone (booked, posted, cancelled with their Reel or by a failed slot) every sentence is as it was.
REBOOK_BELOW = "; its Reel has posted since: tap 📱 Rebook missing posts below"
REBOOK_OPEN = "; its Reel has posted since: open the episode to book it again"
NEXT_SLOT = "its carousel for its next carousel slot (Posting shows it once booked)."


def _stories(co, ids, how):
    """The Stories as the case has them: booked, posted, cancelled alone (the real handler) or with a given reason."""
    if how == "alone":
        assert co.cancel_post(ids["story"]).startswith("⏹ Stories booking cancelled for ")
    elif how == "published":
        co.db.update_scheduled_post(ids["story"], "published", detail={"posted_at": datetime.now(UTC).isoformat()})
    elif how != "pending":
        co.db.update_scheduled_post(ids["story"], "cancelled", detail={"reason": how})


def _reel_posted(co, ids, stories, carousel):
    """The Reel posted (after a retry); its Stories as `stories`; its carousel cancelled with `carousel`'s reason, or
    cancelled alone by the operator."""
    db = co.db
    _stories(co, ids, stories)
    db.update_scheduled_post(ids["reel"], "published", detail={"posted_at": datetime.now(UTC).isoformat()})
    db.update_run(RUN, "published")
    if carousel == "alone":
        assert co.cancel_post(ids["carousel"]).startswith("⏹ Carousel booking cancelled for ")
    else:
        db.update_scheduled_post(ids["carousel"], "cancelled", detail={"reason": carousel})


def _line(page, start):
    return next((x for x in page.split("\n") if x.startswith(start)), None)


def _reel_failed(co, ids, stories, monkeypatch):
    db = co.db
    _stories(co, ids, stories)
    db.update_scheduled_post(ids["reel"], "failed", detail={"error": "the vendor refused it"})
    db.update_scheduled_post(ids["carousel"], "cancelled", detail={"reason": FAILED_SLOT})
    db.update_run(RUN, "failed")
    monkeypatch.setattr(posting_view, "reel_targets", lambda: ["facebook", "instagram"])
    monkeypatch.setattr(posting_view, "reel_failed_platforms", lambda db, run_id: (["instagram"], 0))


# ------------------------------------------------------------------ R-C1: the questions
@pytest.mark.parametrize("tiktok", [False, True])
def test_rc1_the_rebook_question_does_not_promise_stories_cancelled_alone(co, monkeypatch, tiktok):
    ids = _book(co)
    _reel_posted(co, ids, "alone", "alone")
    monkeypatch.setattr(config, "TIKTOK_POSTS", tiktok)
    text, buttons = posting_view.confirm_action(co.db, "rebook", co.db.run_key(RUN))
    assert "Stories" not in text, text
    if tiktok:
        assert "📱 <b>Book carousel and TikTok again?</b>" in text
        assert "Its TikTok is booked for " in text and f" and {NEXT_SLOT} Each posts when due." in text
    else:
        assert "📱 <b>Book carousel again?</b>" in text
        assert ("\n\nIts carousel is booked for its next carousel slot (Posting shows it once booked). It posts when "
                "due. You can cancel the bookings on Posting.") in text
    assert _flat(buttons)[0]["text"] == "✅ Yes, do it"


@pytest.mark.parametrize("tiktok", [False, True])
def test_rc1_the_retry_reel_question_does_not_promise_stories_cancelled_alone(co, monkeypatch, tiktok):
    ids = _book(co)
    _reel_failed(co, ids, "alone", monkeypatch)
    monkeypatch.setattr(config, "TIKTOK_POSTS", tiktok)
    text, _ = posting_view.confirm_action(co.db, "retryreel", co.db.run_key(RUN))
    assert "Stories" not in text, text
    assert ("; its carousel and TikTok are booked again after it." if tiktok
            else "; its carousel is booked again after it.") in text


@pytest.mark.parametrize("tiktok", [False, True])
@pytest.mark.parametrize("how", [FAILED_SLOT, WITH_REEL])
def test_the_questions_still_name_stories_cancelled_with_their_reel_or_a_failed_slot(co, monkeypatch, how, tiktok):
    """Word for word as before: those Stories are booked again, so the questions name them."""
    ids = _book(co)
    _reel_posted(co, ids, how, FAILED_SLOT)
    monkeypatch.setattr(config, "TIKTOK_POSTS", tiktok)
    text, _ = posting_view.confirm_action(co.db, "rebook", co.db.run_key(RUN))
    if tiktok:
        assert "📱 <b>Book Stories, carousel and TikTok again?</b>" in text
        assert "\n\nIts Stories are booked for " in text and ", its TikTok for " in text
        assert f" and {NEXT_SLOT} Each posts when due. You can cancel the bookings on Posting." in text
    else:
        assert "📱 <b>Book Stories and carousel again?</b>" in text
        assert "\n\nIts Stories are booked for " in text and ", its TikTok" not in text
        assert f" and {NEXT_SLOT} Each posts when due. You can cancel the bookings on Posting." in text


@pytest.mark.parametrize("tiktok", [False, True])
@pytest.mark.parametrize("how", [FAILED_SLOT, WITH_REEL])
def test_the_retry_reel_question_still_names_stories_booked_again(co, monkeypatch, how, tiktok):
    ids = _book(co)
    _reel_failed(co, ids, how, monkeypatch)
    monkeypatch.setattr(config, "TIKTOK_POSTS", tiktok)
    text, _ = posting_view.confirm_action(co.db, "retryreel", co.db.run_key(RUN))
    assert ("(retry 1 of 2), after its release checks run again; its Stories, carousel and TikTok are booked again "
            "after it. This can't be undone." if tiktok else "(retry 1 of 2), after its release checks run again; its "
            "Stories and carousel are booked again after it. This can't be undone.") in text, text


# ------------------------------------------------------------------ R-C2: the episode page
@pytest.mark.parametrize("carousel,reel_line", [
    ("alone", "  Carousel: not posted (see below)"),
    (FAILED_SLOT, "  Carousel: cancelled with the failed slot")])
def test_rc2_the_page_gives_no_rebook_advice_for_stories_cancelled_alone(co, carousel, reel_line):
    ids = _book(co)
    _reel_posted(co, ids, "alone", carousel)
    page, buttons = posting_view.posting_episode(co.db, RUN)
    assert _line(page, "📱 <b>Stories</b>") == "📱 <b>Stories</b> · cancelled: you cancelled it", page
    assert _line(page, "  Carousel: ") == reel_line and "Stories and carousel" not in page
    assert "Rebook missing posts below" in _line(page, "🖼 <b>Carousel</b>")   # the carousel is booked again: said
    assert posting_view.REBOOK_LABEL in [b["text"] for b in _flat(buttons)]
    story = _rows(co.db, "story")[0]
    assert posting_view.status_words(co.db, story) == "cancelled: you cancelled it"   # the Posting list's words


@pytest.mark.parametrize("how,why,reel_line", [
    (FAILED_SLOT, "its Reel's slot failed, so it was not posted",
     "  Stories and carousel: cancelled with the failed slot"),
    (WITH_REEL, "you cancelled its Reel", "  Stories and carousel: not posted (see below)")])
def test_the_page_still_advises_rebook_for_stories_booked_again(co, how, why, reel_line):
    ids = _book(co)
    _reel_posted(co, ids, how, FAILED_SLOT)
    page, buttons = posting_view.posting_episode(co.db, RUN)
    assert _line(page, "📱 <b>Stories</b>") == f"📱 <b>Stories</b> · cancelled: {html.escape(why)}{REBOOK_BELOW}"
    assert _line(page, "  Stories and carousel: ") == reel_line
    assert posting_view.REBOOK_LABEL in [b["text"] for b in _flat(buttons)]
    story = _rows(co.db, "story")[0]
    assert posting_view.status_words(co.db, story) == f"cancelled: {why}{REBOOK_OPEN}"


@pytest.mark.parametrize("how", ["pending", "published"])
def test_the_page_with_stories_booked_or_posted_is_as_before(co, how):
    ids = _book(co)
    _reel_posted(co, ids, how, "alone")
    page, buttons = posting_view.posting_episode(co.db, RUN)
    assert _line(page, "🖼 <b>Carousel</b>") == "🖼 <b>Carousel</b> · cancelled: you cancelled it"
    assert "Stories and carousel:" not in page and "  Carousel: " not in page
    assert posting_view.REBOOK_LABEL not in [b["text"] for b in _flat(buttons)]


# ------------------------------------------------------------------ the Reel's cancel question
@pytest.mark.parametrize("tiktok", [False, True])
def test_the_reel_cancel_question_does_not_name_stories_already_cancelled_alone(co, tiktok):
    ids = _book(co)
    if tiktok:
        co.db.add_scheduled_post(RUN, "tiktok", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [])
    _stories(co, ids, "alone")
    text, _ = posting_view.confirm_cancel(co.db, ids["reel"])
    assert "Stories" not in text, text
    assert ("Its Reel, carousel and TikTok bookings are all cancelled, its topic goes back to the queue, and " if tiktok
            else "Its Reel and carousel bookings are cancelled, its topic goes back to the queue, and ") in text


def test_the_reel_cancel_question_with_its_stories_booked_is_as_before(co):
    ids = _book(co)
    text, _ = posting_view.confirm_cancel(co.db, ids["reel"])
    said = "\n\nIts Reel, Stories and carousel bookings are all cancelled, its topic goes back to the queue, and "
    assert said in text, text


# ------------------------------------------------------------------ the Rebook reply and its refusals
def test_the_rebook_reply_says_only_what_it_did_when_nothing_is_booked(co, tmp_path):
    ids = _book(co)
    _reel_posted(co, ids, "alone", "alone")
    for slide in (tmp_path / RUN / "carousel").glob("carousel_slide_*.jpg"):   # nothing left to book
        slide.unlink()
    before = co.db.list_scheduled_posts(("pending", "waiting", "cancelled", "published"), run_id=RUN)
    reply = co.rebook_followers(RUN)
    assert reply == LINE, reply
    assert co.db.list_scheduled_posts(("pending", "waiting", "cancelled", "published"), run_id=RUN) == before


def test_the_rebook_reply_still_says_booked_again_when_it_books(co):
    ids = _book(co)
    _reel_posted(co, ids, "alone", "alone")
    reply = co.rebook_followers(RUN)
    assert reply.startswith("📱 Booked again:\n📱 Stories: not booked (you cancelled it)\n🖼 Carousel: "), reply
    assert reply.count(LINE) == 1


def test_the_rebook_refusals_do_not_name_stories_cancelled_alone(co):
    ids = _book(co)
    _stories(co, ids, "alone")
    key = co.db.run_key(RUN)
    assert co.rebook_followers(RUN) == "📱 The Reel must be posted first; its carousel follows it."
    text, _ = posting_view.confirm_action(co.db, "rebook", key)
    assert "\n\nThe Reel must be posted first; its carousel follows it." in text, text
    co.db.update_scheduled_post(ids["reel"], "published", detail={"posted_at": datetime.now(UTC).isoformat()})
    co.db.update_run(RUN, "published")   # a stale Rebook: the carousel still waits
    assert co.rebook_followers(RUN) == "📱 Its carousel is already booked or posted: see Posting."


def test_the_rebook_refusals_with_stories_booked_are_as_before(co):
    ids = _book(co)
    key = co.db.run_key(RUN)
    assert co.rebook_followers(RUN) == "📱 The Reel must be posted first; its Stories and carousel follow it."
    text, _ = posting_view.confirm_action(co.db, "rebook", key)
    assert "\n\nThe Reel must be posted first; its Stories and carousel follow it." in text, text
    co.db.update_scheduled_post(ids["reel"], "published", detail={"posted_at": datetime.now(UTC).isoformat()})
    co.db.update_run(RUN, "published")
    assert co.rebook_followers(RUN) == "📱 Its Stories and carousel are already booked or posted: see Posting."


def test_the_rebook_audit_name_is_neutral():
    from src.control import audit_action_name
    assert audit_action_name("rebook:r1:tok") == "Book missing posts again"


# ------------------------------------------------------------------ R-C4: the failed slot's write keeps a cancel
def _race(co, monkeypatch, cancel_id):
    """The operator's cancel lands between the pass's list of the Reel's followers and its write over them."""
    db = co.db
    real_list = db.list_scheduled_posts
    fired = []

    def racing_list(statuses=("pending", "waiting"), run_id=None):
        rows = real_list(statuses, run_id=run_id)
        if statuses == ("pending", "waiting") and run_id == RUN and not fired:
            fired.append(co.cancel_post(cancel_id))
        return rows
    monkeypatch.setattr(db, "list_scheduled_posts", racing_list)
    return fired, real_list


@pytest.mark.parametrize("outcome", ["failed", "unknown"])
@pytest.mark.parametrize("kind", ["story", "tiktok"])
def test_rc4_a_cancel_landing_while_the_reel_fails_keeps_its_reason(co, monkeypatch, kind, outcome):
    ids = _book(co)
    db = co.db
    if kind == "tiktok":
        ids["tiktok"] = db.add_scheduled_post(RUN, "tiktok", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [])
    reel = _rows(db, "reel")[0]
    fired, real_list = _race(co, monkeypatch, ids[kind])
    if outcome == "failed":   # its slot: the upload refused
        monkeypatch.setattr(co, "_may_post", lambda run_id: True)
        monkeypatch.setattr(co, "_publish_booking", lambda *a, **k: {"status": "failed",
                                                                     "publish_result": {"error": "x"}})
        co._post_one_due(reel, datetime.fromisoformat(reel["due_at"]))
    else:                     # its upload never answered
        co._unknown_booking(reel, TimeoutError("the upload timed out"))
    monkeypatch.setattr(db, "list_scheduled_posts", real_list)
    assert fired and fired[0].startswith("⏹ ") and "booking cancelled for " in fired[0], fired
    assert [(p["status"], p["detail"]) for p in _rows(db, kind)] == [
        ("cancelled", {"reason": "cancelled by the operator"})]
    others = [k for k in ("story", "carousel", "tiktok") if k != kind and k in ids]
    for other in others:   # the rest of its followers are cancelled with the failed slot, as before
        assert [(p["status"], p["detail"]) for p in _rows(db, other)] == [("cancelled", {"reason": FAILED_SLOT})], other
    if kind == "story":
        assert posting_view.stories_standing(db, RUN) == "cancelled"
    else:
        assert posting_view.tiktok_standing(db, RUN) == "cancelled"


def test_rc4_retry_reel_after_the_race_does_not_book_the_cancelled_stories(co, monkeypatch):
    ids = _book(co)
    db = co.db
    reel = _rows(db, "reel")[0]
    fired, real_list = _race(co, monkeypatch, ids["story"])
    monkeypatch.setattr(co, "_may_post", lambda run_id: True)
    monkeypatch.setattr(co, "_publish_booking", lambda *a, **k: {"status": "failed", "publish_result": {"error": "x"}})
    co._post_one_due(reel, datetime.fromisoformat(reel["due_at"]))
    monkeypatch.setattr(db, "list_scheduled_posts", real_list)
    assert fired
    db.update_run(RUN, "failed")
    monkeypatch.setattr(co, "_reel_failed_platforms", lambda run_id: (["instagram"], 0))
    monkeypatch.setattr(co, "_facebook_finishing", lambda run_id: None)
    monkeypatch.setattr(co, "_receipt_settled", lambda run_id: None)
    monkeypatch.setattr(co.publisher, "build_envelope", lambda *a, **k: {})
    monkeypatch.setattr(co.publisher, "publish_reel", lambda envelope, dry_run=False: {"status": "published"})
    co.alerts.clear()
    reply = co._retry_reel_locked(RUN)
    assert reply.startswith("🔁 Reel re-sent"), reply
    assert [(p["status"], p["detail"]) for p in _rows(db, "story")] == [
        ("cancelled", {"reason": "cancelled by the operator"})]   # 0 Stories rows added
    assert "\n".join([reply, *co.alerts]).count(LINE) == 1


@pytest.mark.parametrize("how", ["alone", "pending", FAILED_SLOT])
def test_the_tiktok_not_booked_notice_names_stories_only_when_they_are_booked(co, monkeypatch, how):
    """A TikTok booking that raises is said once; its notice says what is booked as usual, never Stories you cancelled
    alone (Rebook, Retry Reel and a new booking reach it after their cancel)."""
    ids = _book(co)
    _stories(co, ids, how)
    monkeypatch.setattr(config, "TIKTOK_POSTS", True)

    def broken(run, slot):
        raise RuntimeError("boom")
    monkeypatch.setattr(co, "_book_tiktok_checked", broken)
    co.alerts.clear()
    assert co._book_tiktok(co.db.get_run(RUN), datetime.now(UTC)) == ["🎵 TikTok: not booked (RuntimeError: boom)"]
    said = [a for a in co.alerts if "TikTok not booked" in a]
    assert len(said) == 1, co.alerts
    assert said[0].endswith("boom. The Reel and its carousel are booked as usual." if how == "alone"
                            else "boom. The Reel, its Stories and carousel are booked as usual."), said
