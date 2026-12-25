"""rc86 bot fixes 1, A5: the note and the expiry at the review panel's reason step.

Text typed while a reason step (Reject or Regenerate) was open was deleted with "Type a command, or use the buttons.",
a reply to the panel became an /ask question, and a reason tapped after the step's five minutes answered "This review
changed since this card was drawn" though nothing had changed. Now the text is that decision's note (kept, shown on
the face, saved with the reason), and a late tap says the prompt timed out and how to open it again."""
import json

import pytest

from tests.test_ui01e_review_panel import (
    a_review,
    answers,
    approve_of,
    callback_for,
    caption,
    deliver,
    labels,
    make_bot,
    tap,
)
from tests.test_ui01e_review_panel import clean_chat as clean_chat

NOTE = "The hook promises a secret the film never tells."
UNANSWERED = "Type a command, or use the buttons."


def _open(db, tmp_path, monkeypatch, run_id, verb):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id)
    mid = deliver(bot, db, root, payload, run_id)
    key = db.run_key(run_id)
    tap(bot, f"{'rvr' if verb == 'Reject' else 'rvg'}:{key}", mid)
    return bot, fake, mid, key


def say(bot, text, message_id=901, reply_to=None, handler=None):
    """The operator's message through the bot's own update path (never the panel's method called directly)."""
    asked = []
    message = {"message_id": message_id, "text": text, "chat": {"id": 100}, "from": {"id": 7},
               "date": int(bot.review.clock())}
    if reply_to:
        message["reply_to_message"] = reply_to
    bot._process_update({"update_id": message_id, "message": message},
                        handler or (lambda c, a: asked.append((c, a)) or ""))
    return asked


def _texts(fake):
    return [str(d.get("text") or d.get("caption") or "") for _, d in fake.calls]


def _stored(db, run_id):
    return json.loads(db.get_setting(f"decision_reason:{run_id}") or "null")


@pytest.mark.parametrize(("verb", "chip", "decision", "reason", "toast"), [
    ("Reject", "Facts or wording", "rejected", "facts", "Rejected (Facts or wording)"),
    ("New version", "Hook / story", "regenerate", "hook", "New version started (Hook / story)"),
])
def test_a_note_typed_at_the_reason_step_is_kept_shown_and_saved_with_the_reason(db, tmp_path, monkeypatch, verb,
                                                                                  chip, decision, reason, toast):
    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "note", verb)
    asked = say(bot, NOTE)
    assert f"📝 Note kept: “{NOTE}”" in caption(fake, mid), caption(fake, mid)
    assert chip in [b for row in labels(fake, mid) for b in row]          # the step is still open, with its reasons
    assert 901 in fake.deleted and asked == []                           # read, and nothing else was run
    assert not any(UNANSWERED in t for t in _texts(fake))
    assert db.get_approval("note")["decision"] == "pending" and _stored(db, "note") is None

    assert tap(bot, callback_for(fake, mid, chip), mid) == decision
    assert _stored(db, "note") == {"reason": reason, "text": NOTE, "decision": decision}     # 1 of 1
    assert answers(fake)[-1] == toast
    assert f"📝 Note kept: “{NOTE}”\nAdd to it: type now, or tap Done." in caption(fake, mid)
    say(bot, "And the music drowns the voice.", 902)                     # more words are added, never written over
    assert _stored(db, "note")["text"] == NOTE + "\nAnd the music drowns the voice."


def test_a_reply_to_the_panel_at_the_reason_step_is_the_note_not_a_question(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "reply", "New version")
    asked = say(bot, NOTE, reply_to={"message_id": mid, "caption": "🎬 Review 1 of 1"})
    assert asked == [] and f"📝 Note kept: “{NOTE}”" in caption(fake, mid)
    assert tap(bot, callback_for(fake, mid, "Same again, no reason"), mid) == "regenerate"
    assert _stored(db, "reply") == {"reason": "other", "text": NOTE, "decision": "regenerate"}
    assert answers(fake)[-1] == "New version started (your note is kept)"


def test_in_my_words_after_a_kept_note_decides_with_it_and_a_second_message_is_added(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "words", "Reject")
    say(bot, NOTE)
    say(bot, "The map is wrong too.", 902)
    assert f"📝 Note kept: “{NOTE}\nThe map is wrong too.”" in caption(fake, mid)
    assert tap(bot, callback_for(fake, mid, "In my words"), mid) == "rejected"
    assert _stored(db, "words") == {"reason": "other", "text": NOTE + "\nThe map is wrong too.",
                                    "decision": "rejected"}
    assert bot.review.waiting_input("7") is None                         # nothing more is asked for


def test_keep_it_drops_the_note_and_says_so_and_text_with_no_reason_step_is_still_unanswered(db, tmp_path,
                                                                                            monkeypatch):
    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "keep", "Reject")
    say(bot, NOTE)
    tap(bot, callback_for(fake, mid, "← Keep it as it is"), mid)
    assert answers(fake)[-1] == "Kept. Your note was dropped."
    tap(bot, f"rvr:{key}", mid)
    assert "Note kept" not in caption(fake, mid)
    tap(bot, callback_for(fake, mid, "← Keep it as it is"), mid)
    assert answers(fake)[-1] == "Kept"
    say(bot, "hello", 903)                                               # no reason step: as before
    assert any(UNANSWERED in t for t in _texts(fake)) and db.get_approval("keep")["decision"] == "pending"


@pytest.mark.parametrize(("verb", "choice"), [("Reject", "Facts or wording"), ("New version", "Same again, no reason"),
                                              ("New version", "Voice")])
@pytest.mark.parametrize("restored", [False, True], ids=["still drawn", "restored by the clock"])
def test_a_reason_tapped_after_the_five_minutes_says_the_prompt_timed_out(db, tmp_path, monkeypatch, verb, choice,
                                                                         restored):
    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "late", verb)
    delayed = callback_for(fake, mid, choice)
    deadline = bot.review.view()["face_until"]
    monkeypatch.setattr(bot.review, "clock", lambda: deadline + 30)
    if restored:
        bot.review.tick()
    assert tap(bot, delayed, mid) is None
    assert answers(fake)[-1] == f"That page timed out, so nothing was done. Tap {verb} again."
    assert db.get_approval("late")["decision"] == "pending" and _stored(db, "late") is None
    assert approve_of(fake, mid)          # the Summary is back, with the way to reopen
    assert any(verb in b for row in labels(fake, mid) for b in row)


def test_a_note_outlives_the_timeout_and_the_panel_says_it_is_kept(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _open(db, tmp_path, monkeypatch, "wait", "New version")
    start = bot.review.clock()
    now = [start + 200]
    monkeypatch.setattr(bot.review, "clock", lambda: now[0])
    say(bot, NOTE)                                                       # typing gives the step its 5 minutes again
    now[0] = start + 400
    bot.review.tick()
    assert "Note kept" in caption(fake, mid)
    late = callback_for(fake, mid, "Voice")
    now[0] = start + 200 + 301
    bot.review.tick()
    assert "That page timed out. Tap New version again: your note is kept." in caption(fake, mid)
    tap(bot, late, mid)
    assert answers(fake)[-1] == "That page timed out, so nothing was done. Tap New version again. Your note is kept."
    tap(bot, f"rvg:{key}", mid)
    assert f"📝 Note kept: “{NOTE}”" in caption(fake, mid)
    assert tap(bot, callback_for(fake, mid, "Voice"), mid) == "regenerate"
    assert _stored(db, "wait") == {"reason": "voice", "text": NOTE, "decision": "regenerate"}
