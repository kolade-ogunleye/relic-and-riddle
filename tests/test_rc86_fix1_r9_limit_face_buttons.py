"""rc86 bot fixes 1, fix round 1, R9: the limit face never says "Approve" when Approve is not offered.

At the regeneration limit the review says what still works: "Approve it, edit its text, or reject it." On a version
a check blocks, the Summary shows "Why it's blocked" in Approve's place (review experiment E3), so the face named a
button that is not there. It now names only the buttons the review offers: 0 "Approve" in the limit face when
Approve is not offered."""


from src import control
from tests.test_ui01e_review_panel import a_review, approve_of, caption, deliver, labels, make_bot, tap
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
    assert "🔄 Choose a new version" in summary and not approve_of(fake, mid)
    assert tap(bot, f"rvg:{key}", mid) is None
    face = caption(fake, mid)
    assert face.endswith("<b>🔄 No more new versions</b>\n" + NOT_OFFERED)
    assert face.count("Approve") == 0                                 # the tip: "Approve it, edit its text, ..."
    assert {"✏️ Edit text", "❌ Reject"} <= set(summary)                    # what it names is on the review it goes back to
    assert labels(fake, mid) == [["← Back to the review", "🏠 Dashboard"]]
    assert db.get_approval("blk")["decision"] == "pending"


def test_an_approvable_version_s_limit_face_still_names_approve(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _at_the_limit(db, tmp_path, monkeypatch, "ok", passing=True)
    assert approve_of(fake, mid)
    tap(bot, f"rvg:{key}", mid)
    assert caption(fake, mid).endswith("<b>🔄 No more new versions</b>\n" + OFFERED)


def test_the_words_follow_what_is_offered():
    assert control.no_more_versions_words() == control.no_more_versions_words(True) == OFFERED
    assert control.no_more_versions_words(False) == NOT_OFFERED and "Approve" not in NOT_OFFERED
