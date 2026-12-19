"""r5 (2026-12-19): a review card whose post text an earlier release wrote says so, on every surface that holds it.

A release that changes how the post text is written (74fd2b0d: the Facebook opening and the credit authors) made every
card sent before it fail publishable.checked_review_copy ("the reel.facebook_caption to be posted is not what the review
card showed"), and the card said "Posting held · post text needs attention", the words of an edit after review. The
card's record now names the release that wrote it (publishable.BUILT_BY) and digests the text it was written from
(MADE_FROM): the same text with a different copy is a change of code. Such a card says "Made before this release",
offers Resend for review (it writes the card again, with the text this release posts), and still never posts as it
is. An edit after the card, or a card this release wrote, keeps the words it had. A record written before this release
(neither field) counts as an earlier release's."""
import pytest

from src import control, notice_conditions, publishable, review_evidence
from tests import test_ui01e_review_panel as panel
from tests.test_qf157_review_evidence import button, callback

MADE_BEFORE = "Made before this release · resend it for review to post it"
EDIT_HOLD = "Posting held · post text needs attention"
NOTE = "made before this release: resend it for review to post it"   # Status, Reviews, the panel item


def _release(monkeypatch, label):
    monkeypatch.setattr(publishable, "current_release", lambda: label, raising=False)


def _new_writer(monkeypatch):
    """This release writes the Facebook caption differently from the one that wrote the card (as 74fd2b0d did)."""
    written = publishable.card_copy

    def card_copy(meta, youtube=False, tiktok=False):
        copy = written(meta, youtube=youtube, tiktok=tiktok)
        if "reel.facebook_caption" in copy:
            copy["reel.facebook_caption"] = "It opens on the hook now.\n\n" + copy["reel.facebook_caption"]
        return copy
    monkeypatch.setattr(publishable, "card_copy", card_copy)


def _card(db, tmp_path, monkeypatch, *, legacy=False):
    """A card sent by release rc81 (or, `legacy`, recorded before cards named their release), then rc82 installed."""
    panel.clean_chat.__wrapped__(monkeypatch)
    _release(monkeypatch, "v1.0.0-rc81")
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    mid = panel.deliver(bot, db, root, payload, root.name)
    assert button(fake, mid, "Approve & post")   # what rc81 wrote, rc81 posts
    record = publishable.load_record(db, root.name)
    if legacy:
        old = {k: v for k, v in record.items() if k not in ("built_by", "made_from")}
        publishable.save_record(db, root.name, old, release=panel_report(root))
    _release(monkeypatch, "v1.0.0-rc82")
    _new_writer(monkeypatch)
    return bot, fake, root, mid


def panel_report(root):
    import json
    return json.loads((root / "release_report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("legacy", [False, True], ids=["named-release", "recorded-before-r5"])
def test_a_card_an_earlier_release_wrote_says_so_and_offers_resend(db, tmp_path, monkeypatch, legacy):
    bot, fake, root, mid = _card(db, tmp_path, monkeypatch, legacy=legacy)
    evidence = review_evidence.ReviewEvidence.load(db, root.name)
    assert evidence.posted.get("made_before_release") is True
    assert evidence.hold == MADE_BEFORE
    bot.review.draw()
    shown = panel.caption(fake, mid)
    assert MADE_BEFORE in shown and EDIT_HOLD not in shown
    offered = [b["text"] for row in panel.rows(fake, mid) for b in row]
    assert "Approve & post" not in offered                                # still held: it never posts as it is
    assert button(fake, mid, "Resend for review") == f"resend:{db.run_key(root.name)}"
    bot._handle_callback(callback(button(fake, mid, "Open Posts"), mid, "posts", 7, 100))
    posts = panel.caption(fake, mid)
    assert MADE_BEFORE in posts and "made before this release, which writes it differently" in posts
    assert "reel.facebook_caption" in posts


def test_approve_on_a_card_an_earlier_release_wrote_is_refused_in_its_words(db, tmp_path, monkeypatch):
    panel.clean_chat.__wrapped__(monkeypatch)
    _release(monkeypatch, "v1.0.0-rc81")
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    mid = panel.deliver(bot, db, root, payload, root.name)
    approve = button(fake, mid, "Approve & post")
    _release(monkeypatch, "v1.0.0-rc82")
    _new_writer(monkeypatch)
    assert bot._handle_callback(callback(approve, mid, "stale", 7, 100)) is None
    assert db.get_approval(root.name)["decision"] == "pending"            # nothing approved, nothing posted
    assert any(MADE_BEFORE in (a or "") for a in panel.answers(fake))


def test_an_edit_after_the_card_keeps_its_own_words(db, tmp_path, monkeypatch):
    """The text the card was written from changed since: an edit, whatever the release."""
    bot, fake, root, mid = _card(db, tmp_path, monkeypatch)
    run = db.get_run(root.name)
    edited = dict(run["script_payload"], caption=run["script_payload"]["caption"] + " Edited after review.")
    with db._conn() as conn:
        import json
        conn.execute("UPDATE runs SET script_payload_json=? WHERE run_id=?", (json.dumps(edited), root.name))
    evidence = review_evidence.ReviewEvidence.load(db, root.name)
    assert evidence.posted.get("error") and not evidence.posted.get("made_before_release")
    assert evidence.hold == EDIT_HOLD


def test_a_card_this_release_wrote_keeps_its_own_words(db, tmp_path, monkeypatch):
    """Written by this release from the same text, yet different now (its topic or a setting changed): not a release."""
    panel.clean_chat.__wrapped__(monkeypatch)
    _release(monkeypatch, "v1.0.0-rc82")
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    panel.deliver(bot, db, root, payload, root.name)
    _new_writer(monkeypatch)
    evidence = review_evidence.ReviewEvidence.load(db, root.name)
    assert evidence.posted.get("error") and evidence.hold == EDIT_HOLD


def test_status_reviews_and_the_panel_item_name_it_as_the_card_does(db, tmp_path, monkeypatch):
    bot, fake, root, mid = _card(db, tmp_path, monkeypatch)
    note = NOTE
    assert note in control.status_text(db, None)
    reviews, _ = control.make_command_handler(db, lambda: None, lambda: "")("creviews", "")
    assert note in reviews
    item = next(i for i in notice_conditions._reviews(db) if i["key"].endswith("reviews"))
    assert note[:1].upper() + note[1:] in item["body"]


def test_a_booking_held_by_a_card_an_earlier_release_wrote_names_the_release(db, tmp_path, monkeypatch):
    """At the slot (publisher.build_envelope, main's carousel base) the hold names the release, with Make a new
    version (the blocked booking's remedy): still raised, so nothing is sent."""
    from src.release import ReleaseBlocked
    bot, fake, root, mid = _card(db, tmp_path, monkeypatch)
    run = db.get_run(root.name)
    payload = run["script_payload"]
    record = publishable.load_record(db, root.name)
    topic = publishable.topic_for(db, payload.get("topic_id") or run.get("topic_id"))
    meta = publishable.envelope_metadata(payload, topic, ai_label=record.get("ai_label"))
    with pytest.raises(ReleaseBlocked, match="made before this release.*Make a new version"):
        publishable.check_envelope(meta, record, False, payload)
    edited = dict(payload, caption=payload["caption"] + " Edited.")
    with pytest.raises(ReleaseBlocked) as held:
        publishable.check_envelope(publishable.envelope_metadata(edited, topic, ai_label=record.get("ai_label")),
                                   record, False, edited)
    assert "made before this release" not in str(held.value)


def test_unchanged_text_from_an_earlier_release_still_posts(db, tmp_path, monkeypatch):
    """A release that writes the same text holds nothing: a card is held only when its copy differs."""
    panel.clean_chat.__wrapped__(monkeypatch)
    _release(monkeypatch, "v1.0.0-rc81")
    bot, fake = panel.make_bot(db, monkeypatch)
    root, payload = panel.a_review(db, tmp_path, monkeypatch, "episode")
    panel.deliver(bot, db, root, payload, root.name)
    _release(monkeypatch, "v1.0.0-rc82")
    assert review_evidence.ReviewEvidence.load(db, root.name).hold == ""
    assert NOTE not in control.status_text(db, None)


def test_a_timed_out_card_an_earlier_release_wrote_says_resend_makes_it_again(db, tmp_path, monkeypatch):
    from datetime import UTC, datetime
    bot, fake, root, mid = _card(db, tmp_path, monkeypatch)
    db.set_setting("review-stale:" + root.name, datetime.now(UTC).isoformat())   # its window passed (QF-70)
    item = next(i for i in notice_conditions._timed_out(db) if i["key"].endswith("timed-out"))
    assert "made before this release" in item["body"]
    assert item["actions"] == [{"text": "Resend for review", "callback_data": f"resend:{db.run_key(root.name)}"}]
    assert "timed out · " + NOTE in control.status_text(db, None)
