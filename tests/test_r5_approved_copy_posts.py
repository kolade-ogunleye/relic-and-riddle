"""r5 (lander ruling, 2026-12-19): an approved booking posts exactly the copy the operator approved.

Production blocked the approved Gol Gumbaz Reel at its slot: "the reel.facebook_caption to be posted is not what the
review card showed". rc82 (74fd2b0d, "Facebook opening") moves the caption's long context paragraph after its
question: the same words in another order, and every booked Reel and the pending review were held. A later release
must never change or block approved text because its own builders changed: a run whose card was approved sends the
card's strings themselves (publishable.APPROVED_COPY; the publishers' field builders read them), and the current
checks still run on them. An edit after approval is still refused (the approval's binding). A pending review keeps
the rebuilt-against-shown comparison (tests/test_r5_card_made_before_release.py)."""
import pytest

from src import platform_copy, publishable, publisher
from src.release import ReleaseBlocked
from tests import test_qf43_publishable_card as qf43
from tests.test_qf43_publishable_card import CAROUSEL, PAYLOAD, _carousel_coordinator, _send

VIDEO = "master.mp4"


@pytest.fixture
def stone(tmp_path):
    """QF-43's run_stone review (tests/test_qf43_publishable_card.review)."""
    return qf43.review.__wrapped__(tmp_path)


def _approve(db):
    """The card sent by _send (message 300) approved there, as a Telegram approval binds it."""
    from src.telegram_state import put, review_fingerprint
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET telegram_message_id=300, decision='approved', decided_by='telegram:555' "
                     "WHERE run_id='run_stone'")
    put(db, "review-card", "run_stone:300", review_fingerprint(db, "run_stone"))
    return publishable.load_record(db, "run_stone")["copy"]


def _rc82_orders_facebook_differently(monkeypatch):
    """A later release writes Facebook's text in another order (74fd2b0d moved the context paragraph after the
    question): the same words, so only the order differs from what was approved."""
    written = platform_copy.platform_captions

    def captions(caption, title=""):
        out = dict(written(caption, title))
        parts = out[platform_copy.FACEBOOK].split("\n\n")
        if len(parts) > 1:
            out[platform_copy.FACEBOOK] = "\n\n".join(parts[1:] + parts[:1])
        return out
    monkeypatch.setattr(platform_copy, "platform_captions", captions)


def _envelope(db, run_dir, payload=PAYLOAD):
    video = run_dir / VIDEO
    return publisher.MetaPublisher(db=db, publishers=[]).build_envelope("run_stone", video, video, video, payload)


def test_an_approved_booking_posts_exactly_the_approved_text_after_a_release_reorders_it(stone, monkeypatch):
    from src import config
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    db, run_dir = stone
    _send(db, monkeypatch)
    approved = _approve(db)
    _rc82_orders_facebook_differently(monkeypatch)
    rebuilt = publishable.card_copy(_meta_of(db))
    assert rebuilt["reel.facebook_caption"] != approved["reel.facebook_caption"]          # rc82 would write it so
    assert sorted(rebuilt["reel.facebook_caption"].split()) == sorted(approved["reel.facebook_caption"].split())
    meta = _envelope(db, run_dir)["metadata"]                                             # not blocked
    reel = publisher.reel_fields(meta)                                                    # what Upload-Post sends
    assert reel == {"title": approved["reel.title"], "caption": approved["reel.caption"],
                    "facebook_caption": approved["reel.facebook_caption"],
                    "first_comment": approved["reel.first_comment"]}
    assert publisher.facebook_text(meta) == approved["reel.facebook_caption"]            # the direct Facebook Reel
    assert (meta["caption"], meta["first_comment"]) == (approved["reel.caption"], approved["reel.first_comment"])
    short = publisher.youtube_short_fields(meta)
    assert (short["title"], short["description"], ", ".join(short["tags"]), short["first_comment"]) == (
        approved["short.title"], approved["short.description"], approved["short.tags"], approved["short.first_comment"])


def test_an_edit_after_approval_outside_edit_text_is_still_refused(stone, monkeypatch):
    from src.telegram_state import publication_problem
    db, run_dir = stone
    _send(db, monkeypatch)
    _approve(db)
    assert publication_problem(db, "run_stone") is None
    edited = dict(PAYLOAD, caption=PAYLOAD["caption"] + " Added after approval.")
    db.update_run("run_stone", "approved", script_payload=edited)
    assert "changed after you approved" in (publication_problem(db, "run_stone") or "")   # every publisher boundary


def test_approved_text_that_fails_a_current_check_is_held_with_that_reason(stone, monkeypatch):
    """The current checks run on the approved text: two platforms receiving one text (platform_copy) is held."""
    db, run_dir = stone
    _send(db, monkeypatch)
    _approve(db)
    record = publishable.load_record(db, "run_stone")
    copy = dict(record["copy"], **{"reel.facebook_caption": record["copy"]["reel.caption"]})
    publishable.save_record(db, "run_stone", dict(record, copy=copy))   # as an earlier release let it through
    with pytest.raises(ReleaseBlocked) as held:
        _envelope(db, run_dir)
    assert "not what the review card showed" not in str(held.value)
    assert str(held.value) == " ".join(publishable.post_problems(
        publishable.card_copy({**_meta_of(db), publishable.APPROVED_COPY: copy}), metadata=_meta_of(db),
        screen="booking"))


def _meta_of(db):
    record = publishable.load_record(db, "run_stone")
    return publishable.envelope_metadata(PAYLOAD, publishable.topic_for(db, "stone_city"), ai_label=record["ai_label"])


def test_an_approved_carousel_posts_its_approved_captions_after_a_release_changes_them(stone, monkeypatch):
    from src import script_engine
    db, run_dir = stone
    coordinator, sent, post = _carousel_coordinator(db, run_dir, monkeypatch)
    _send(db, monkeypatch, CAROUSEL)
    approved = _approve(db)
    written = script_engine.neutral_cues
    monkeypatch.setattr(script_engine, "neutral_cues", lambda text: "Inside the hill.\n\n" + written(text))
    assert publishable.carousel_captions(publishable.carousel_base(CAROUSEL, approved["hashtags"].split()))[
        "carousel.instagram"] != approved["carousel.instagram"]                         # this release writes another
    assert post() == "published"
    caption = sent[-1]
    assert caption.by_platform == {"instagram": approved["carousel.instagram"],
                                   "facebook": approved["carousel.facebook"]}
    assert publisher._batch_caption("carousel", caption, ["facebook"]) == approved["carousel.facebook"]
    assert publisher._batch_caption("carousel", caption, ["instagram"]) == approved["carousel.instagram"]


def test_an_approved_story_posts_after_a_release_changes_the_text_builders(stone, monkeypatch):
    from PIL import Image
    db, run_dir = stone
    (run_dir / "stories").mkdir(exist_ok=True)
    frames = []
    for n in (1, 2):
        Image.new("RGB", (20, 20)).save(run_dir / "stories" / f"story_{n:02d}.jpg")
        frames.append(str(run_dir / "stories" / f"story_{n:02d}.jpg"))
    coordinator, sent, _ = _carousel_coordinator(db, run_dir, monkeypatch)
    _send(db, monkeypatch, CAROUSEL)
    _approve(db)
    _rc82_orders_facebook_differently(monkeypatch)
    import src.release
    monkeypatch.setattr(src.release, "story_credit_problems", lambda folder: [])   # these frames carry no photo
    post_id = db.add_scheduled_post("run_stone", "story", None, frames)
    out = coordinator._post_photos({"id": post_id, "run_id": "run_stone", "kind": "story", "files": frames},
                                   db.get_run("run_stone"), "story")
    assert out == "published", (_dbg(db), coordinator.alerts)


def _dbg(db):
    return [dict(p) for p in db.list_scheduled_posts(("failed", "pending", "published"))]


def _blocked_reel(db, run_dir, monkeypatch):
    """Booking 27's state: an approved Reel held at its slot by rc82's reorder, its Story cancelled by "the Reel did
    not post"; then the release that posts the approved text is installed."""
    from datetime import UTC, datetime, timedelta

    from PIL import Image
    (run_dir / "stories").mkdir(exist_ok=True)
    for n in (1, 2):
        Image.new("RGB", (20, 20)).save(run_dir / "stories" / f"story_{n:02d}.jpg")
    coordinator, _, _ = _carousel_coordinator(db, run_dir, monkeypatch)
    _send(db, monkeypatch, CAROUSEL)
    _approve(db)
    db.update_run("run_stone", "scheduled")
    due = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    reel = db.add_scheduled_post("run_stone", "reel", due, [])
    db.update_scheduled_post(reel, "blocked", detail={
        "reasons": ["Not posted: the reel.facebook_caption to be posted is not what the review card showed."]})
    story = db.add_scheduled_post("run_stone", "story", due, [str(run_dir / "stories" / "story_01.jpg")])
    db.update_scheduled_post(story, "cancelled", detail={"reason": "the Reel did not post"})
    _rc82_orders_facebook_differently(monkeypatch)
    return coordinator, reel


def test_a_blocked_reel_is_booked_again_from_posting_with_its_story(stone, monkeypatch):
    from datetime import UTC, datetime

    from src import posting_view
    db, run_dir = stone
    coordinator, reel = _blocked_reel(db, run_dir, monkeypatch)
    _, buttons = posting_view.posting_episode(db, "run_stone")
    again = next(b for row in buttons for b in row if b["text"].startswith("⏭ Book again"))
    _, post_id, revision = again["callback_data"].split(":")
    said = coordinator.move_post(int(post_id), revision)                     # one action
    assert "booked again for" in said, said
    booked = next(p for p in db.list_scheduled_posts(("pending",), run_id="run_stone") if p["kind"] == "reel")
    assert booked["id"] == reel and datetime.fromisoformat(booked["due_at"]) > datetime.now(UTC)
    stories = [p for p in db.list_scheduled_posts(("pending",), run_id="run_stone") if p["kind"] == "story"]
    assert len(stories) == 1 and datetime.fromisoformat(stories[0]["due_at"]) > datetime.fromisoformat(
        booked["due_at"])                                                    # its Story, after the Reel again
    assert coordinator.move_post(int(post_id), revision).startswith("⏭ Already moved")   # a replayed tap: once


def test_a_blocked_reel_still_held_is_not_booked_again(stone, monkeypatch):
    db, run_dir = stone
    coordinator, reel = _blocked_reel(db, run_dir, monkeypatch)
    db.update_run("run_stone", "scheduled", script_payload=dict(CAROUSEL, caption=CAROUSEL["caption"] + " Edited."))
    from src.posting_view import booking_revision
    due = next(p for p in db.list_scheduled_posts(("blocked",)) if p["id"] == reel)["due_at"]
    said = coordinator.move_post(reel, booking_revision(due))
    assert said.startswith("⏭ Not booked again") and "changed after you approved" in said
    assert [p["status"] for p in db.list_scheduled_posts(("blocked",)) if p["id"] == reel] == ["blocked"]
