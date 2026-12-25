"""rc86 bot fixes 1, fix round 1, R9: the limit face never says "Approve" when Approve is not offered.

At the regeneration limit the review says what still works: "Approve it, edit its text, or reject it." On a version
a check blocks, the Summary shows "Why it's blocked" in Approve's place (review experiment E3), so the face named a
button that is not there. It now names only the buttons the review offers: 0 "Approve" in the limit face when
Approve is not offered."""
from types import SimpleNamespace

import pytest

from src import control
from tests.test_ui01e_review_panel import a_review, caption, deliver, labels, make_bot, tap
from tests.test_ui01e_review_panel import clean_chat as clean_chat

LIMIT = control.MAX_REGENERATIONS
OFFERED = "This video has had 2, the most allowed.\nApprove it, edit its text, or reject it."
NOT_OFFERED = "This video has had 2, the most allowed.\nEdit its text, or reject it."


def _at_the_limit(db, tmp_path, monkeypatch, run_id, passing):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id, passing=passing)
    db.set_setting(control.REGENERATIONS_PREFIX + run_id, str(LIMIT))
    mid = deliver(bot, db, root, payload, run_id)
    return bot, fake, mid, db.run_key(run_id)


def _named(rows):
    return [text for row in rows for text in row]


def test_a_blocked_version_s_limit_face_names_only_the_buttons_that_are_there(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _at_the_limit(db, tmp_path, monkeypatch, "blk", passing=False)
    summary = _named(labels(fake, mid))
    assert "⛔ Why it's blocked" in summary and "Approve & post · Topic 1" not in summary
    assert tap(bot, f"rvg:{key}", mid) is None
    face = caption(fake, mid)
    assert face.endswith("🔄 <b>No more new versions</b>\n" + NOT_OFFERED)
    assert face.count("Approve") == 0                                 # the tip: "Approve it, edit its text, ..."
    assert {"Edit text", "Reject"} <= set(summary)                    # what it names is on the review it goes back to
    assert labels(fake, mid) == [["← Back to the review"]]
    assert db.get_approval("blk")["decision"] == "pending"


def test_an_approvable_version_s_limit_face_still_names_approve(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _at_the_limit(db, tmp_path, monkeypatch, "ok", passing=True)
    assert "Approve & post · Topic 1" in _named(labels(fake, mid))
    tap(bot, f"rvg:{key}", mid)
    assert caption(fake, mid).endswith("🔄 <b>No more new versions</b>\n" + OFFERED)


def test_the_words_follow_what_is_offered():
    assert control.no_more_versions_words() == control.no_more_versions_words(True) == OFFERED
    assert control.no_more_versions_words(False) == NOT_OFFERED and "Approve" not in NOT_OFFERED


@pytest.mark.parametrize("hold, said", [
    ("", "No more new versions. This video has had 2, the most allowed. Approve it, edit its text, or reject it."),
    ("Blocked by a check", "No more new versions. This video has had 2, the most allowed. Edit its text, or reject "
                           "it.")], ids=["approve-offered", "held"])
def test_a_legacy_card_s_answer_names_approve_only_when_its_approve_would_be_taken(db, tmp_path, monkeypatch, hold,
                                                                                    said):
    from src import telegram_bot
    from tests import test_ui02_receipt_and_v2_card as cards
    bot, calls, key = cards.v2_review(db, tmp_path, monkeypatch)
    db.set_setting(control.REGENERATIONS_PREFIX + "v2u", str(LIMIT))
    if hold:   # its Approve is refused with this hold (the same reading the approve decision makes)
        monkeypatch.setattr(telegram_bot.ReviewEvidence, "load", classmethod(lambda cls, *a, **k: SimpleNamespace(
            hold=hold)))
    assert bot._handle_callback(cards.tap(f"regen:{key}")) is None
    assert cards.answers(calls) == [said]
    assert db.get_approval("v2u")["decision"] == "pending"
