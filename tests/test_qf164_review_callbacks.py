"""Decisions are bound to the acknowledged panel, delivery and reason prompt."""

import pytest

from tests.test_ui01e_review_panel import a_review, answers, approve_of, callback_for, deliver, make_bot, tap
from tests.test_ui01e_review_panel import clean_chat as clean_chat


@pytest.mark.parametrize("shared", [False, True], ids=["deleted-card", "reused-card"])
def test_undo_requires_a_fresh_approve(db, tmp_path, monkeypatch, shared):
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "first")
    original = deliver(bot, db, root, payload, "first")
    if shared:
        root, payload = a_review(db, tmp_path, monkeypatch, "second")
        deliver(bot, db, root, payload, "second")
    old_approve = approve_of(wire, original)
    assert tap(bot, old_approve, original, "approve") == "approved"
    tap(bot, f"rvua:{db.run_key('first')}", original, "undo")
    current = bot.review.board()
    assert original == current                 # rc92: the approved card stays; the Undo brings the review back on it

    assert tap(bot, old_approve, original, "old-approve") is None
    assert db.get_approval("first")["decision"] == "pending"
    assert answers(wire)[-1] == "This review changed since this card was drawn, so nothing was done."
    assert tap(bot, approve_of(wire, current), current, "new-approve") == "approved"


@pytest.mark.parametrize("other_run", [False, True], ids=["same-run", "different-run"])
def test_saved_reject_reason_cannot_execute_a_new_regenerate_prompt(db, tmp_path, monkeypatch, other_run):
    bot, wire = make_bot(db, monkeypatch)
    for name in ("first", "second"):
        root, payload = a_review(db, tmp_path, monkeypatch, name)
        mid = deliver(bot, db, root, payload, name)
    tap(bot, callback_for(wire, mid, "Reject"), mid, "reject")
    saved_reason = callback_for(wire, mid, "Facts or wording")
    tap(bot, callback_for(wire, mid, "← Keep it as it is"), mid, "keep")
    if other_run:
        tap(bot, f"rvshow:{db.run_key('second')}", mid, "page")
    tap(bot, callback_for(wire, mid, "🔄 New version"), mid, "regenerate")

    assert tap(bot, saved_reason, mid, "late-reject") is None
    assert [db.get_approval(name)["decision"] for name in ("first", "second")] == ["pending", "pending"]
    assert bot.review.view()["face"] == "regen"
    assert not any(db.get_setting(f"decision_reason:{name}") for name in ("first", "second"))
    assert tap(bot, callback_for(wire, mid, "Facts or wording"), mid, "current-reason") == "regenerate"


@pytest.mark.parametrize(("verb", "choice"), [("Reject", "Facts or wording"), ("New version", "Same again, no reason")])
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
    assert answers(wire)[-1] == f"That page timed out, so nothing was done. Tap {verb} again."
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
        tap(bot, callback_for(wire, mid, "← Keep it as it is"), mid, "keep")
        tap(bot, callback_for(wire, mid, "🔄 New version"), mid, "regen")
        return matched

    monkeypatch.setattr(telegram_state, "card_matches", after_telegram_switch)
    assert tap(bot, reason, mid, "late-reject") is None
    assert db.get_approval("race")["decision"] == "pending"
    assert db.get_setting("decision_reason:race") is None
