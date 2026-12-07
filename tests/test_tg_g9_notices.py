"""Telegram G9 (release-gate rows): the notifications panel's conditions and notices.

QF-188: tied or absent review deadlines never abort the condition scan; a failed read keeps the condition's last known
item; a fresh or failed scan never lets the pin say "All clear"; a newly available button is refreshed without ringing.
QF-185: unrelated notices never share a key, so none overwrites another's retained record; an aggregate keeps its
members. QF-200: bulk Dismiss all info / Undo act on the exact items they were shown for; Restore never reopens a
superseded item; one open item per key; an old "Approved" never stands beside "Posted".

A fake Bot API keeps ids, edits and pins; nothing calls Telegram."""
import json

import pytest
from test_ui01b_dashboard_in_place import a_pending_review, counted_now
from test_ui01f_repost import Chat

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


def notes():
    from src import notifications
    return notifications


def conditions():
    from src import notice_conditions
    return notice_conditions


def real_bot(db, monkeypatch):
    """The bot with its real renderer and the REAL condition scan (no stand-in): its first tick is a fresh pin."""
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    chat = Chat()
    monkeypatch.setattr(bot, "_api", chat)
    monkeypatch.setattr(bot, "_queue_navigation", lambda work: work() or True)
    monkeypatch.setattr(bot, "_delete_soon", bot.delete_message)
    monkeypatch.setattr(bot, "start_progress_ticker", lambda run_id: None)
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    bot.layout.repost.sleep = lambda s: None
    return bot, chat


def pin(bot, chat):
    """The renderer's next round, and the pinned panel's text as the chat shows it."""
    from src.telegram_layout import slot_message
    bot.layout._heartbeat = 0.0
    bot.layout.tick(force=True)
    return notes().plain(chat.messages[slot_message(bot.db, "notifications")]["text"])


def open_by_key(db, prefix):
    return [i for i in notes().open_items(db) if i["dedupe_key"].startswith(prefix)]


# ------------------------------------------------------------------ QF-188
@pytest.mark.parametrize("deadline", [1_900_000_000.0, None], ids=["tied", "absent"])
def test_qf188_two_reviews_with_the_same_or_no_deadline_are_both_listed_on_a_fresh_pin(db, tmp_path, monkeypatch,
                                                                                       deadline):
    a_pending_review(db, tmp_path, "rvA", expires=deadline)
    a_pending_review(db, tmp_path, "rvB", expires=deadline)
    bot, chat = real_bot(db, monkeypatch)
    text = pin(bot, chat)
    assert "All clear" not in text and "Checks incomplete" not in text
    assert "2 need you" in text or "1 needs you" in text   # the reviews item (plus any other condition) is counted
    [item] = open_by_key(db, "cond:reviews")
    assert item["title"] == "Reviews waiting" and item["subject"] == "2" and item["cond_count"] == 2
    names = [db.run_label("rvA"), db.run_label("rvB")]
    assert all(n in notes().plain(item["body"]) for n in names)
    assert notes().checks(db) == "ok"


def test_qf188_a_failed_first_scan_says_checks_incomplete_never_all_clear(db, tmp_path, monkeypatch):
    a_pending_review(db, tmp_path, "rvA")
    bot, chat = real_bot(db, monkeypatch)

    real, broken = db.list_pending_approvals, {"now": True}

    def reads():
        if broken["now"]:
            raise RuntimeError("database is locked")
        return real()
    monkeypatch.setattr(db, "list_pending_approvals", reads)
    text = pin(bot, chat)
    assert "All clear" not in text and "Nothing needs you, and there is nothing new" not in text
    # an empty panel says "Checks incomplete"; one with another condition (photo sets) says it beside the counts
    assert text.startswith("🔔 Checks incomplete") or text.splitlines()[0].endswith("· checks incomplete")
    assert notes().checks(db) == "failed"
    broken["now"] = False   # the read works again: the next round lists the review and the header claims no gap
    text = pin(bot, chat)
    assert open_by_key(db, "cond:reviews") and "checks incomplete" not in text.lower()


def test_qf188_a_whole_scan_that_raises_says_checks_incomplete(db, monkeypatch):
    bot, chat = real_bot(db, monkeypatch)

    def broken(db_):
        raise RuntimeError("the database is busy")
    monkeypatch.setattr(conditions(), "current", broken)
    text = pin(bot, chat)
    assert text.startswith("🔔 Checks incomplete") and "All clear" not in text


def test_qf188_a_failed_proposal_read_keeps_its_item_and_the_other_conditions(db, tmp_path, monkeypatch):
    from src import improve
    a_pending_review(db, tmp_path, "rvA", expires=1_900_000_000.0)
    ready = [{"id": "p1", "title": "Rule 1", "status": "ready"}]
    monkeypatch.setattr(improve, "proposals", lambda db_, status=None: ready)
    conditions().sync(db)
    [proposal] = open_by_key(db, "cond:proposals")

    def broken(db_, status=None):
        raise OSError("the improvement ledger could not be read")
    monkeypatch.setattr(improve, "proposals", broken)
    conditions().sync(db)
    assert [i["id"] for i in open_by_key(db, "cond:proposals")] == [proposal["id"]]   # preserved, not resolved
    assert notes().get(db, proposal["id"])["state"] == "open"
    assert open_by_key(db, "cond:reviews")                                          # the others still read
    assert notes().checks(db) == "failed"
    text, _ = notes().render(db)
    assert "checks incomplete" in notes().plain(text)                               # said beside the counts


def test_qf188_a_failed_read_of_a_per_run_condition_keeps_every_item_under_its_prefix(db, monkeypatch):
    from src import control
    topic = db.list_all_topics()[0]["id"]
    db.create_run("late1", topic)
    db.update_run("late1", "failed", error="RuntimeError: x", master_video_path="m.mp4")
    monkeypatch.setattr(control, "_worth_resuming", lambda r: True)
    conditions().sync(db)
    [late] = open_by_key(db, "cond:late:")

    def broken(db_):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(control, "rerenderable", broken)
    conditions().sync(db)
    assert notes().get(db, late["id"])["state"] == "open"


def test_qf188_a_newly_available_show_reviews_button_is_refreshed_without_ringing(db, tmp_path):
    from src.telegram_layout import put_slot
    a_pending_review(db, tmp_path, "rvA", expires=1_900_000_000.0)
    conditions().sync(db, now=1_000.0)
    [item] = open_by_key(db, "cond:reviews")
    assert item["actions"] == [{"text": "🎬 Reviews", "callback_data": "creviews:"}]
    notes().clear_pushes(db, [i["id"] for i in notes().pending_pushes(db)])
    put_slot(db, "review", 4242)                  # the review panel is now in the chat
    counts = conditions().sync(db, now=2_000.0)
    [after] = open_by_key(db, "cond:reviews")
    assert after["id"] == item["id"] and counts["updated"] >= 1
    assert after["actions"] == [{"text": "🎬 Show reviews", "callback_data": "rvshow:"}]
    assert item["id"] not in [i["id"] for i in notes().pending_pushes(db)]   # a button change alone never rings
    assert after["updated_at"] == item["updated_at"]   # nor moves the item up the list


def test_qf188_an_unchanged_condition_still_writes_nothing(db, tmp_path):
    counted_now(db)   # no photo count finishes between the syncs (QF-137)
    a_pending_review(db, tmp_path, "rvA", expires=1_900_000_000.0)
    conditions().sync(db)
    rev = notes().revision(db)
    conditions().sync(db)
    assert notes().revision(db) == rev


def test_qf188_the_header_rule():
    n = notes()
    assert n.header(0, 0, checked="") == "🔔 <b>Checks incomplete</b>"
    assert n.header(0, 0, checked="failed") == "🔔 <b>Checks incomplete</b>"
    assert n.header(0, 0, checked="ok") == "🔔 <b>All clear</b>"
    assert n.header(2, 0, checked="failed") == "🔔 <b>2 need you</b> · checks incomplete"
    assert n.header(2, 1, checked="") == "🔔 <b>2 need you</b> · 1 info"
    assert json.dumps(n.header(0, 3)) == json.dumps("🔔 Nothing needs you · 3 info")
