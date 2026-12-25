"""Decisions are bound to the acknowledged panel, delivery and reason prompt."""

import pytest

from src import config, telegram_bot
from tests.test_telegram_cards_v2 import offline_v2_bot, ready_v2_review, v2_callback
from tests.test_ui01e_review_panel import a_review, answers, callback_for, deliver, make_bot, tap
from tests.test_ui01e_review_panel import clean_chat as clean_chat


@pytest.mark.parametrize("shared", [False, True], ids=["deleted-card", "reused-card"])
def test_undo_requires_a_fresh_approve(db, tmp_path, monkeypatch, shared):
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "first")
    original = deliver(bot, db, root, payload, "first")
    if shared:
        root, payload = a_review(db, tmp_path, monkeypatch, "second")
        deliver(bot, db, root, payload, "second")
    old_approve = callback_for(wire, original, "Approve & post · Topic 1")
    assert tap(bot, old_approve, original, "approve") == "approved"
    tap(bot, f"rvua:{db.run_key('first')}", original, "undo")
    current = bot.review.message()
    assert (original, current) == (102, 102)   # rc92: the approved card stays; the Undo brings the review back on it

    assert tap(bot, old_approve, original, "old-approve") is None
    assert db.get_approval("first")["decision"] == "pending"
    assert answers(wire)[-1] == "This review changed since this card was drawn, so nothing was done."
    assert tap(bot, callback_for(wire, current, "Approve & post · Topic 1"), current, "new-approve") == "approved"


@pytest.mark.parametrize("other_run", [False, True], ids=["same-run", "different-run"])
def test_saved_reject_reason_cannot_execute_a_new_regenerate_prompt(db, tmp_path, monkeypatch, other_run):
    bot, wire = make_bot(db, monkeypatch)
    for name in ("first", "second"):
        root, payload = a_review(db, tmp_path, monkeypatch, name)
        mid = deliver(bot, db, root, payload, name)
    tap(bot, callback_for(wire, mid, "Reject"), mid, "reject")
    saved_reason = callback_for(wire, mid, "Facts or wording")
    tap(bot, callback_for(wire, mid, "← Keep it"), mid, "keep")
    if other_run:
        tap(bot, f"rvp:{db.run_key('second')}", mid, "page")
    tap(bot, callback_for(wire, mid, "Regenerate"), mid, "regenerate")

    assert tap(bot, saved_reason, mid, "late-reject") is None
    assert [db.get_approval(name)["decision"] for name in ("first", "second")] == ["pending", "pending"]
    assert bot.review.view()["face"] == "regen"
    assert not any(db.get_setting(f"decision_reason:{name}") for name in ("first", "second"))
    assert tap(bot, callback_for(wire, mid, "Facts or wording"), mid, "current-reason") == "regenerate"


@pytest.mark.parametrize(("verb", "choice"), [("Reject", "Facts or wording"), ("Regenerate", "Redo without a note")])
def test_reason_deadline_is_checked_before_any_decision(db, tmp_path, monkeypatch, verb, choice):
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "first")
    mid = deliver(bot, db, root, payload, "first")
    tap(bot, callback_for(wire, mid, verb), mid, "prompt")
    delayed = callback_for(wire, mid, choice)
    deadline = bot.review.view()["face_until"]
    monkeypatch.setattr(bot.review, "clock", lambda: deadline + 30)

    assert tap(bot, delayed, mid, "late-choice") is None
    assert db.get_approval("first")["decision"] == "pending"
    # rc86 A5: the step's own time ran out and nothing about the review changed, so the answer says that
    assert answers(wire)[-1] == f"That prompt timed out, so nothing was done. Tap {verb} again."
    assert db.get_setting("decision_reason:first") is None


def test_prompt_replaced_while_checking_the_media_cannot_commit(db, tmp_path, monkeypatch):
    from src import telegram_state

    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "race")
    mid = deliver(bot, db, root, payload, "race")
    tap(bot, callback_for(wire, mid, "Reject"), mid, "reject")
    reason = callback_for(wire, mid, "Facts or wording")
    check = telegram_state.card_matches

    def after_telegram_switch(*args):
        matched = check(*args)
        tap(bot, callback_for(wire, mid, "← Keep it"), mid, "keep")
        tap(bot, callback_for(wire, mid, "Regenerate"), mid, "regen")
        return matched

    monkeypatch.setattr(telegram_state, "card_matches", after_telegram_switch)
    assert tap(bot, reason, mid, "late-reject") is None
    assert db.get_approval("race")["decision"] == "pending"
    assert db.get_setting("decision_reason:race") is None
    assert bot.review.view()["face"] == "regen"


@pytest.fixture
def v2(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True)
    bot, calls = offline_v2_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work())
    root = ready_v2_review(db, tmp_path, monkeypatch=monkeypatch, passing=True)
    payload = db.get_run(root.name)["script_payload"]
    mid = bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, root.name)

    def press(data, query):
        return bot._handle_callback({"data": data, "id": query, "from": {"id": 555},
                                     "message": {"message_id": mid, "chat": {"id": 555}}})

    return calls, press, root.name


def test_v2_keep_and_a_new_reject_question_invalidate_the_old_reason(db, v2):
    calls, press, run = v2
    press(v2_callback(calls, "❌ Reject"), "question-1")
    old_reason = v2_callback(calls, "Facts or wording")
    assert press(v2_callback(calls, "← Keep it"), "keep") == "kept"
    assert press(old_reason, "late") is None
    assert db.get_approval(run)["decision"] == "pending"

    assert press(v2_callback(calls, "❌ Reject"), "question-2") == "reject_prompt"
    current_reason = v2_callback(calls, "Facts or wording")
    assert press(old_reason, "later") is None
    assert db.get_approval(run)["decision"] == "pending"
    assert press(current_reason, "current") == "rejected"


def test_v2_expired_reason_restores_the_summary_without_a_decision(db, v2, monkeypatch):
    import time
    calls, press, run = v2
    press(v2_callback(calls, "❌ Reject"), "question")
    reason = v2_callback(calls, "Facts or wording")
    after = time.time() + 330
    monkeypatch.setattr(telegram_bot.time, "time", lambda: after)
    assert press(reason, "expired") is None
    assert db.get_approval(run)["decision"] == "pending"
    assert v2_callback(calls, "🚀 Approve & post")


def test_v2_undo_then_old_approve_on_the_same_video_leaves_it_pending(db, v2):
    calls, press, run = v2
    old_approve = v2_callback(calls, "🚀 Approve & post")
    assert press(old_approve, "approve") == "approved"
    assert press(v2_callback(calls, "↩️ Undo approval"), "undo") == "undone"
    assert press(old_approve, "stale-approve") is None
    assert db.get_approval(run)["decision"] == "pending"
    assert press(v2_callback(calls, "🚀 Approve & post"), "approve-again") == "approved"


def test_v2_delayed_approve_keeps_undo_and_an_old_unversioned_undo_can_refresh_it(db, v2):
    calls, press, run = v2
    approve = v2_callback(calls, "🚀 Approve & post")
    assert press(approve, "approve") == "approved"
    undo = v2_callback(calls, "↩️ Undo approval")
    assert press(approve, "duplicate") is None
    assert v2_callback(calls, "↩️ Undo approval") == undo
    assert press(f"undoappr:{db.run_key(run)}", "pre-upgrade") is None
    assert db.get_approval(run)["decision"] == "approved"
    assert press(v2_callback(calls, "↩️ Undo approval"), "current") == "undone"
