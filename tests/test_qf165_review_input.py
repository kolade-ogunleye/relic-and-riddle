"""Text input and issue evidence retain the owner and review the operator saw."""

import time

import pytest

from src import config, free_llm
from src.control import make_command_handler
from tests.test_ui01e_review_panel import a_review, callback_for, caption, deliver, make_bot, rows, tap, typed
from tests.test_ui01e_review_panel import clean_chat as clean_chat


def two_reviews(db, tmp_path, monkeypatch):
    bot, wire = make_bot(db, monkeypatch)
    for name, expires in (("first", 4_000_000_000), ("second", 3_000_000_000)):
        root, payload = a_review(db, tmp_path, monkeypatch, name)
        mid = deliver(bot, db, root, payload, name, closes=expires)
    return bot, wire, mid


def test_switching_review_disarms_the_caption_prompt(db, tmp_path, monkeypatch):
    bot, wire, mid = two_reviews(db, tmp_path, monkeypatch)
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    assert bot.review.armed("7")
    tap(bot, f"rvshow:{db.run_key('second')}", mid, "switch")
    assert bot.review.view()["run"] == "second"
    before = db.get_run("second")["script_payload"]
    edits = []
    handler = make_command_handler(db, lambda: None, lambda: "", run_actions={
        "edit": lambda run, changes, **kw: edits.append(run) or db.update_run(
            run, "pending_approval", script_payload={**before, **changes}) or "Edited"})
    typed(bot, "A caption meant for the first review", handler=handler)
    assert edits == [] and db.get_run("second")["script_payload"] == before
    assert not bot.review.armed()


def test_only_the_operator_who_armed_this_revision_can_supply_its_caption(db, tmp_path, monkeypatch):
    bot, wire, mid = two_reviews(db, tmp_path, monkeypatch)
    bot.approver_ids.add("8")
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    seen = []

    def handler(command, args):
        seen.append((command, args))
        return "Edited"

    bot._process_update({"message": {"message_id": 908, "from": {"id": 8}, "chat": {"id": 100},
                                     "text": "This belongs to someone else"}}, handler)
    assert seen == []
    if not bot.review.armed("7"):                      # what they typed was answered on the screen: the page is opened again
        bot.review.open("first")
        mid = bot.review.board()
        tap(bot, callback_for(wire, mid, "Edit text"), mid, "again")
    revision = db.get_approval("first")["revision"]
    typed(bot, "An intentional caption", handler=handler)
    assert seen == [("edittext", f"{db.run_key('first')}@{revision} An intentional caption")]


@pytest.mark.parametrize("with_keyboard", [False, True])
def test_reply_to_earlier_edit_never_supplies_the_current_prompt(db, tmp_path, monkeypatch, with_keyboard):
    from src.notifications import plain

    bot, wire, mid = two_reviews(db, tmp_path, monkeypatch)
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit-first")
    quote = {"message_id": mid, "caption": plain(caption(wire, mid))}
    if with_keyboard:
        quote["reply_markup"] = {"inline_keyboard": rows(wire, mid)}
    tap(bot, f"rvshow:{db.run_key('second')}", mid, "select-second")
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit-second")
    calls = []
    msg = {"message_id": 908, "from": {"id": 7}, "chat": {"id": 100},
           "reply_to_message": quote, "text": "This answers the first prompt"}
    bot._process_update({"message": msg}, lambda cmd, args: calls.append((cmd, args)))
    assert calls == [] and bot.review.armed("7")
    assert "earlier review" in caption(wire, mid)


def test_redelivery_before_the_edit_handler_starts_preserves_the_new_cut(db, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from main import PipelineCoordinator
    bot, wire, mid = two_reviews(db, tmp_path, monkeypatch)
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    coordinator = object.__new__(PipelineCoordinator)
    coordinator.db = db
    coordinator.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    checked = []

    def verify(payload, topic, **kw):
        checked.append(payload)
        raise ValueError("Unexpected fact check on a superseded edit")

    coordinator._verify_final_copy = verify
    handler = make_command_handler(db, lambda: None, lambda: "", run_actions={"edit": coordinator.edit_copy})
    replies = []
    original = db.get_run("first")["script_payload"]

    def after_redelivery(command, args):
        db.record_approval("first", original["topic_id"], mid)
        replies.append(handler(command, args))
        return replies[-1]

    typed(bot, "Text sent for the older cut", handler=after_redelivery)
    assert not checked and replies == ["This review changed since this card was drawn, so nothing was done."]
    assert db.get_run("first")["script_payload"] == original


@pytest.mark.parametrize("select_second", [False, True], ids=["second-arrived", "same-message-edited"])
@pytest.mark.parametrize("with_keyboard", [False, True], ids=["caption-only", "with-keyboard"])
def test_issue_is_filed_on_the_run_in_the_replied_card(db, tmp_path, monkeypatch, select_second, with_keyboard):
    from src.notifications import plain
    bot, wire = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "first")
    mid = deliver(bot, db, root, payload, "first")
    quoted = {"message_id": mid, "caption": plain(caption(wire, mid))}
    if with_keyboard:
        quoted["reply_markup"] = {"inline_keyboard": rows(wire, mid)}
    root, payload = a_review(db, tmp_path, monkeypatch, "second")
    deliver(bot, db, root, payload, "second")
    if select_second:
        tap(bot, f"rvshow:{db.run_key('second')}", mid, "switch")
    assert bot.review.view()["run"] == ("second" if select_second else "first")
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues")
    monkeypatch.setattr(free_llm, "ready", lambda: False)
    monkeypatch.setattr(bot, "_typed_panel", lambda screen=None: None)
    monkeypatch.setattr(bot, "start_operator_job", lambda title, work, **kw: work())
    handler = make_command_handler(db, lambda: None, lambda: "")

    message = {"message_id": 909, "date": int(time.time()), "from": {"id": 7}, "chat": {"id": 100},
               "text": "/issue Check the title on this card", "reply_to_message": quoted}
    bot._process_update({"message": message}, handler)
    issue, = db.list_open_issues()
    assert issue["run_id"] == "first"
    report, = config.ISSUES_DIR.glob("*.md")
    assert "[Replied card]:" in report.read_text(encoding="utf-8")
