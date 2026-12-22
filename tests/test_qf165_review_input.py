"""Text input and issue evidence retain the owner and review the operator saw."""

import json
import re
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


@pytest.mark.parametrize("switch", ["rvshow:", "rvp:2"])
def test_switching_review_disarms_the_caption_prompt(db, tmp_path, monkeypatch, switch):
    bot, wire, mid = two_reviews(db, tmp_path, monkeypatch)
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit")
    assert bot.review.armed("7")
    tap(bot, switch, mid, "switch")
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
    assert seen == [] and bot.review.armed("7")
    revision = db.get_approval("first")["revision"]
    typed(bot, "An intentional caption", handler=handler)
    assert seen == [("edittext", f"{db.run_key('first')}@{revision} An intentional caption")]


@pytest.mark.parametrize(("start", "decision"), [("rvr", "rejected"), ("rvg", "regenerate")])
def test_extra_note_follows_its_decided_review_across_ordered_reposts(db, tmp_path, monkeypatch, start, decision):
    from src.telegram_state import get

    bot, wire, original = two_reviews(db, tmp_path, monkeypatch)
    key = db.run_key("first")
    proof = get(db, "review-card", f"first:{original}")
    tap(bot, f"{start}:{key}", original)
    assert tap(bot, f"rvs:{key}:hook", original) == decision
    quoted = {"message_id": original, "caption": caption(wire, original),
              "reply_markup": {"inline_keyboard": rows(wire, original)}}
    for _ in range(2):
        current = bot.layout.repost.rebuild("review", urgent=True)["review"]
    assert db.get_approval("first")["telegram_message_id"] == original
    assert get(db, "review-card", f"first:{original}") == proof
    assert not get(db, "review-card", f"first:{current}")
    assert bot.review.armed("7")
    rejected_text = {"message_id": 908, "from": {"id": 7}, "chat": {"id": 100},
                     "reply_to_message": quoted, "text": "Reply to a removed copy"}
    bot._process_update({"message": rejected_text}, lambda cmd, args: "")
    assert not json.loads(db.get_setting("decision_reason:first")).get("text")
    typed(bot, "The hook promises more than the film shows.", 909)
    assert json.loads(db.get_setting("decision_reason:first"))["text"] == "The hook promises more than the film shows."
    assert db.get_approval("first")["decision"] == decision
    assert db.get_approval("second")["decision"] == "pending"


@pytest.mark.parametrize("with_keyboard", [False, True])
def test_reply_to_earlier_edit_never_supplies_the_current_prompt(db, tmp_path, monkeypatch, with_keyboard):
    from src.notifications import plain

    bot, wire, mid = two_reviews(db, tmp_path, monkeypatch)
    tap(bot, callback_for(wire, mid, "Edit text"), mid, "edit-first")
    quote = {"message_id": mid, "caption": plain(caption(wire, mid))}
    if with_keyboard:
        quote["reply_markup"] = {"inline_keyboard": rows(wire, mid)}
    tap(bot, "rvshow:", mid, "select-second")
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


def test_legacy_paste_and_reply_are_bound_to_the_opened_form(db, monkeypatch):
    from tests.test_telegram_cards_v2 import offline_v2_bot

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    bot, _ = offline_v2_bot(db, monkeypatch)
    bot.approver_ids.add("556")
    edits = []

    def edit(run, changes, expected_revision=None):
        edits.append((run, changes, expected_revision))
        return "Saved"

    command = make_command_handler(db, lambda: None, lambda: "", run_actions={"edit": edit})
    monkeypatch.setattr(bot, "_run_command", lambda handler, verb, args, target=None: handler(verb, args))
    monkeypatch.setattr(bot, "start_operator_job", lambda title, work, **kw: work())
    monkeypatch.setattr(bot, "notify", lambda *a, **k: 12)
    forms = []

    def handler(verb, args):
        result = command(verb, args)
        if verb == "edit":
            forms.append(result[0] if isinstance(result, tuple) else result)
        return result

    topic = db.list_all_topics()[0]["id"]
    for n, run in enumerate(("first", "second"), 1):
        db.create_run(run, topic)
        db.update_run(run, "pending_approval", script_payload={"caption": "Original", "title": run})
        db.record_approval(run, topic, n)
        drawn = f"edit:{db.run_key(run)}:{db.get_approval(run)['revision']:x}"   # as cards draw it (TG G1 F7)
        callback = {"id": f"edit-{n}", "from": {"id": 555}, "message": {"message_id": n, "chat": {"id": 555}},
                    "data": drawn}
        bot._process_update({"callback_query": callback}, handler)
    first, second = [re.search(r"\[edit run [^\]]+\]", form)[0] for form in forms]

    def post(text, actor=555, reply=None):
        bot._process_update({"message": {"message_id": 30, "from": {"id": actor}, "chat": {"id": 555}, "text": text,
                                         "reply_to_message": {"text": reply} if reply else None}}, handler)

    post("caption: Missing form")
    post(first + "\ncaption: Former form")
    post("caption: Old reply", reply=first)
    post(second + "\ncaption: Another operator", actor=556)
    assert not edits
    post(second + "\ncaption: Intended edit")
    assert edits == [("second", {"caption": "Intended edit"}, db.get_approval("second")["revision"])]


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
        tap(bot, f"rvp:{db.run_key('second')}", mid, "switch")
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
