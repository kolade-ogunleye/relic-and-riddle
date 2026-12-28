"""rc86 bot fixes 1, A4: what the operator types to decide or change something is in the audit log, as a tap is.

A decision made by typed text on the review panel (reject or regenerate "in my words"), a caption typed after Edit
text, a note typed after a reason chip, and `/photos N upload` arming the upload wizard wrote no audit row: the panel
and the wizard take the message before the command path's audit. Each now writes one row naming the action; the typed
words themselves are not copied to the log (the button path records none either)."""
import pytest

from src import control
from tests.test_ui01e_review_panel import (
    a_review,
    callback_for,
    deliver,
    make_bot,
    tap,
)
from tests.test_ui01e_review_panel import clean_chat as clean_chat

WORDS = "The hook promises a secret the film never tells."


def _audit(db):
    with db._conn() as conn:
        return [tuple(r) for r in conn.execute("SELECT user_id, action, payload, status FROM audit_log ORDER BY id")]


def _say(bot, db, text, message_id=901, handler=None):
    """The operator's message through the bot's own update path; returns the audit rows it added."""
    before = _audit(db)
    bot._process_update({"update_id": message_id, "message": {
        "message_id": message_id, "text": text, "chat": {"id": 100}, "from": {"id": 7, "username": "op"},
        "date": int(bot.review.clock())}}, handler or (lambda c, a: ""))
    return _audit(db)[len(before):]


def _review(db, tmp_path, monkeypatch, run_id):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id)
    mid = deliver(bot, db, root, payload, run_id)
    return bot, fake, mid, db.run_key(run_id)


@pytest.mark.parametrize(("opens", "decision"), [("rvr", "rejected"), ("rvg", "regenerate")])
def test_a_decision_typed_in_my_words_writes_one_row_naming_it(db, tmp_path, monkeypatch, opens, decision):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "words")
    tap(bot, f"{opens}:{key}", mid)
    tap(bot, callback_for(fake, mid, "In my words"), mid)
    rows = _say(bot, db, WORDS)
    assert db.get_approval("words")["decision"] == decision
    assert rows == [("7", "typed", f"rvtw:{key}:{decision}", "allowed")]            # exactly 1; base: 0
    assert control.audit_action_name(rows[0][2]) == "In my words"
    # the words are stored once, where the action keeps them (the decision's reason); the log names the action only
    assert WORDS in (db.get_setting("decision_reason:words") or "")
    assert not any("hook" in str(row).lower() for row in _audit(db))


def test_a_caption_typed_after_edit_text_writes_one_row(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "edit")
    tap(bot, f"rve:{key}", mid)
    rows = _say(bot, db, "A new caption for the Reel.", handler=lambda c, a: "✅ Changed.")
    assert rows == [("7", "typed", f"rvte:{key}", "allowed")]
    assert control.audit_action_name(rows[0][2]) == "New post text"


def test_a_note_typed_after_a_reason_chip_writes_one_row(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "note")
    tap(bot, f"rvr:{key}", mid)
    tap(bot, callback_for(fake, mid, "Facts or wording"), mid)
    rows = _say(bot, db, WORDS)
    assert rows == [("7", "typed", f"rvtn:{key}", "allowed")]
    assert control.audit_action_name(rows[0][2]) == "Decision note"


def test_a_note_kept_at_the_reason_step_writes_one_row(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "kept")
    tap(bot, f"rvg:{key}", mid)
    assert _say(bot, db, WORDS) == [("7", "typed", f"rvtn:{key}", "allowed")]


def test_photos_upload_arming_the_wizard_writes_one_command_row(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    bot.show_dashboard("home")
    topic = db.list_all_topics()[0]["id"]
    rows = _say(bot, db, "/photos 1 upload")
    assert rows == [("7", "command", "/photos 1 upload", "allowed")]
    assert bot.image_wizard().load(100, 7)["topic"] == topic                         # the wizard is armed


def test_activity_names_a_typed_decision_in_plain_words(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _review(db, tmp_path, monkeypatch, "seen")
    tap(bot, f"rvr:{key}", mid)
    tap(bot, callback_for(fake, mid, "In my words"), mid)
    _say(bot, db, WORDS)
    activity = control.make_command_handler(db, lambda **k: "", lambda: None, assets_dir=tmp_path)("audit", "")
    assert "(<i>typed</i>) → In my words\n" in f"{activity}\n" and "rvtw" not in activity   # the name, no code
