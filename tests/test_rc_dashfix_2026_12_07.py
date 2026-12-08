"""rc-dashfix (2026-12-07, dev bot at 72364944): the home dashboard lost every button after the operator tapped "Resend
for review" on a timed-out review's Needs-you item. The item's action runs as a tap on the dashboard
(_dispatch_in_dashboard), and the one-shot rule ("decision buttons: disabled before acting") sent
editMessageReplyMarkup with an empty keyboard to the tapped message: the dashboard. The Resend's reply is only a toast
and D-13 saw no change in the count (a timed-out review still waits), so nothing drew home again.

Driven through the real dispatch (poll_once, `_process_update`) with the fake Bot API of test_ui01e_review_panel, which
keeps every call; the wire guard's tests run the real `_api` against a fake `_post`. Nothing calls Telegram."""
import json
from types import SimpleNamespace

import pytest
from test_rc_uifix_2026_12_07 import Inline, press
from test_ui01e_review_panel import a_review, deliver, make_bot

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


def _keyboard(data):
    markup = data.get("reply_markup")
    if markup is None:
        return None
    return (json.loads(markup) if isinstance(markup, str) else markup).get("inline_keyboard")


def _rows(fake, mid):
    markup = fake.messages[mid].get("reply_markup")
    return json.loads(markup)["inline_keyboard"] if markup else []


def _callbacks(fake, mid):
    return [b["callback_data"] for row in _rows(fake, mid) for b in row]


def _bare_dashboard_edits(fake, dash):
    """Every edit of the dashboard's message that carried no keyboard (in Telegram: its buttons removed)."""
    return [(m, d) for m, d in fake.calls
            if m.startswith("editMessage") and str(d.get("message_id")) == str(dash) and not _keyboard(d)]


def _startup_home(db, tmp_path, monkeypatch):
    """The dev bot's start (main.py, bot mode): the startup card drawn as the dashboard, the renderer ticking; a review
    delivered and timed out (its Needs-you item offers Resend for review), then a new review delivered (21:12)."""
    from src.control import startup_dashboard_card
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    bot.startup_card = lambda: startup_dashboard_card(db, mode="bot", assets_dir=config.ASSETS_DIR)
    dash = bot.show_dashboard(*bot.startup_card())
    bot.layout.tick(force=True)
    timed_out = a_review(db, tmp_path, monkeypatch, "run_richat")
    deliver(bot, db, *timed_out, "run_richat")
    assert db.mark_review_stale("run_richat")
    bot.timeout_notice("run_richat")                       # its item: Resend for review · Details
    bot.layout.tick(force=True)
    deliver(bot, db, *a_review(db, tmp_path, monkeypatch, "run_nazca"), "run_nazca")
    bot.layout.tick(force=True)
    dash = bot._current_panel(dash)
    assert "🎬 Reviews (2)" in [b["text"] for row in _rows(fake, dash) for b in row]
    return bot, fake, dash, timed_out


def _resend_from_its_item(bot, db, review):
    """The operator opens the timed-out review's item on the pinned panel and taps Resend for review (main's
    resend_for_review: the review is delivered again; its reply is a toast)."""
    from src import notifications as notes
    from src.telegram_layout import slot_message
    root, payload = review

    def handler(command, args):
        assert command == "resend"
        bot.send_approval_request(root / "master.mp4", root / "thumbnail_cover.jpg", payload, db.resolve_run(args))
        return "📨 Sending it for review again…"
    [item] = [i for i in notes.open_items(db) if i["dedupe_key"] == "fail:run_richat"]
    [action] = [a for a in item["actions"] if a["callback_data"].startswith("resend:")]
    pin = slot_message(db, "notifications")
    press(bot, f"n:{item['id']}", pin, handler, 30)                              # its item page
    press(bot, f"n:{item['id']}:{notes.action_ref(action)}", pin, handler, 31)   # Resend for review


# ------------------------------------------------------------------------------------------------ the root cause
def test_a_resend_from_its_item_leaves_the_dashboard_its_buttons(db, tmp_path, monkeypatch):
    """The dev bot's sequence: startup card, renderer ticks, a review delivered, Resend for review on the timed-out
    review's item delivering a second one. No edit of the dashboard goes out without its keyboard, and home keeps
    every button."""
    bot, fake, dash, timed_out = _startup_home(db, tmp_path, monkeypatch)
    before = _callbacks(fake, dash)
    fake.calls.clear()
    _resend_from_its_item(bot, db, timed_out)
    for _ in range(3):
        bot.layout.tick(force=True)
    assert (db.get_approval("run_richat") or {}).get("decision") == "pending"   # resent: it waits again
    assert _bare_dashboard_edits(fake, dash) == []
    assert _callbacks(fake, bot._current_panel(dash)) == before
    assert "creviews:" in before and len(before) >= 5


def test_control_a_one_shot_tap_on_a_card_still_disables_its_buttons(db, tmp_path, monkeypatch):
    """The one-shot rule stays for a card (not the dashboard): a Resend tapped on an earlier chat's notice card has its
    buttons removed before acting, so a second tap cannot repeat it."""
    bot, fake, dash, timed_out = _startup_home(db, tmp_path, monkeypatch)
    resend = {"text": "📨 Resend for review", "callback_data": f"resend:{db.run_key('run_richat')}"}
    card = bot.notify("⌛ No decision on run_richat.", buttons=[resend], record_alert=False, group="needs")
    fake.calls.clear()
    press(bot, f"resend:{db.run_key('run_richat')}", card, lambda c, a: "📨 Sending it for review again…", 40)
    assert [_keyboard(d) for m, d in fake.calls if m == "editMessageReplyMarkup" and d["message_id"] == card] == [[]]
    assert _bare_dashboard_edits(fake, dash) == []


# ------------------------------------------------------------------------------------------------ the wire guard
def _on_the_wire(bot, fake, monkeypatch, undeletable=()):
    """The bot's real _api again, its HTTP post answered by the fake Bot API; returns the requests that went out.
    `undeletable`: messages Telegram refuses to delete (a copy over 48 h old)."""
    from src import telegram_bot
    sent = []

    def post(url, timeout=30, **kw):
        method = url.rsplit("/", 1)[-1]
        data = dict(kw.get("data") or {})
        sent.append((method, data))
        asked = (json.loads(data["message_ids"]) if method == "deleteMessages"
                 else [data.get("message_id")] if method == "deleteMessage" else [])
        if any(int(m) in undeletable for m in asked):
            return SimpleNamespace(headers={"content-type": "application/json"}, status_code=400, ok=False,
                                   json=lambda: {"ok": False, "description": "Bad Request: message can't be deleted "
                                                                           "for everyone"})
        result = fake(method, timeout=timeout, **kw)
        return SimpleNamespace(headers={"content-type": "application/json"}, status_code=200, ok=True,
                               json=lambda: {"ok": True, "result": result})
    monkeypatch.setattr(telegram_bot, "_post", post)
    monkeypatch.setattr(bot, "_api", telegram_bot.TelegramApprovalBot._api.__get__(bot))
    return sent


def test_guard_a_strip_of_the_dashboard_never_goes_out(db, tmp_path, monkeypatch):
    """Whatever path asks (a retired button, a one-shot rule, a future caller), an editMessageReplyMarkup that would
    leave the dashboard with no keyboard while its screen has buttons is not sent."""
    bot, fake, dash, _ = _startup_home(db, tmp_path, monkeypatch)
    before = _callbacks(fake, dash)
    sent = _on_the_wire(bot, fake, monkeypatch)
    bot._strip_buttons(dash)
    assert [m for m, _ in sent] == []
    assert _callbacks(fake, dash) == before


def test_guard_a_text_edit_of_the_dashboard_without_a_keyboard_goes_as_asked_and_is_logged(
        db, tmp_path, monkeypatch, caplog):
    """Round 2 (the guard is drop-only): an editMessageText of the live dashboard with no reply_markup while its screen
    has buttons is sent as asked, never given buttons; the log names its caller, so a regression shows there."""
    import logging
    bot, fake, dash, _ = _startup_home(db, tmp_path, monkeypatch)
    text = bot._content[dash][0]
    sent = _on_the_wire(bot, fake, monkeypatch)
    with caplog.at_level(logging.WARNING, logger="src.telegram_bot"):
        bot._api("editMessageText", data={"chat_id": bot.chat_id, "message_id": dash, "text": text,
                                          "parse_mode": "HTML"})
    [(method, data)] = sent
    assert method == "editMessageText" and "reply_markup" not in data
    [said] = [r.getMessage() for r in caplog.records if "has no buttons while its screen had some" in r.getMessage()]
    assert "test_guard_a_text_edit" in said                               # the caller is named


def test_guard_a_tombstone_of_an_old_dashboard_copy_stays_bare(db, tmp_path, monkeypatch):
    """Review finding 1: a re-post whose old dashboard copy Telegram refuses to delete (over 48 h) tombstones it with
    no keyboard. The old id is an alias of the new dashboard, but it is not the live message: the guard never gives
    the tombstone home's buttons."""
    from src.layout_repost import STUCK_TEXT
    bot, fake, dash, _ = _startup_home(db, tmp_path, monkeypatch)
    sent = _on_the_wire(bot, fake, monkeypatch, undeletable={dash})
    bot.layout.rebuild("dashboard")
    assert bot._current_panel(dash) != dash                               # re-posted: a new live dashboard
    [(method, data)] = [(m, d) for m, d in sent if m.startswith("editMessage") and int(d["message_id"]) == dash]
    assert method == "editMessageText" and data["text"] == STUCK_TEXT and _keyboard(data) == []
    assert _rows(fake, dash) == []
    assert "creviews:" in _callbacks(fake, bot._current_panel(dash))        # the live copy keeps its buttons


def test_guard_a_caption_after_a_photo_never_gets_an_earlier_screens_buttons(db, tmp_path, monkeypatch):
    """Review finding 2: the dashboard showed "Post this for real?" with its promote button, then a photo was drawn in
    it; a caption edit with no buttons went out with the earlier screen's promote button. It goes as asked."""
    from src.telegram_ui import HOME
    bot, fake, dash, (root, _) = _startup_home(db, tmp_path, monkeypatch)
    promote = {"text": "✅ Yes, post it", "callback_data": "promote:r1:tok"}
    bot.show_dashboard("🔴 <b>Post this for real?</b>", [[promote], [HOME]])
    dash = bot._current_panel(dash)
    sent = _on_the_wire(bot, fake, monkeypatch)
    bot.edit_message_media(dash, root / "thumbnail_cover.jpg", "A photo", [[HOME]])
    sent.clear()
    bot.edit_message_any(dash, "Photo set approved.", is_media=True)
    [(method, data)] = [(m, d) for m, d in sent if m.startswith("editMessage")]
    assert method == "editMessageCaption"
    assert "promote:" not in json.dumps(_keyboard(data) or [])


def test_a_photo_screens_reply_keeps_a_way_home(db, tmp_path, monkeypatch):
    """Round 2 (d): an imgok reply drawn in a photo screen carries ← and 🏠 (nav), never no buttons (mkeep and cov
    have branches of their own before it)."""
    bot, fake, dash, (root, _) = _startup_home(db, tmp_path, monkeypatch)
    from src.telegram_ui import HOME
    bot.edit_message_media(dash, root / "thumbnail_cover.jpg", "A cover", [[HOME]])
    fake.calls.clear()
    press(bot, "imgok:01_topic", dash, lambda c, a: "✅ Pictures approved.", 60)
    [(method, data)] = [(m, d) for m, d in fake.calls if m == "editMessageCaption" and d["message_id"] == dash]
    assert any(b["callback_data"] == "cdash:" for row in _keyboard(data) for b in row)


def test_guard_control_other_messages_and_screens_without_buttons_are_drawn_as_asked(db, tmp_path, monkeypatch):
    """The guard reads only the dashboard, and only while its screen has buttons: a card's strip still goes out, and a
    dashboard screen drawn without buttons is drawn as it is."""
    bot, fake, dash, _ = _startup_home(db, tmp_path, monkeypatch)
    card = bot.notify("A card", buttons=[{"text": "x", "callback_data": "cdash:"}], record_alert=False, group="needs")
    sent = _on_the_wire(bot, fake, monkeypatch)
    bot._strip_buttons(card)
    assert [(m, _keyboard(d)) for m, d in sent] == [("editMessageReplyMarkup", [])]
    sent.clear()
    assert bot.edit_message_text(dash, "⏳ <b>Working…</b>", buttons=None)
    assert [(m, _keyboard(d)) for m, d in sent] == [("editMessageText", [])]


# ------------------------------------------------------------------------------------------------ automatic redraws
def test_every_automatic_redraw_of_home_carries_its_buttons(db, tmp_path, monkeypatch):
    """D-13 (a review arrives, is decided), QF-115 (the photo-set count), the return home after idling and a dashboard
    another process asked the renderer for: every edit of the dashboard carries its keyboard."""
    import time
    bot, fake, dash, _ = _startup_home(db, tmp_path, monkeypatch)
    fake.calls.clear()
    deliver(bot, db, *a_review(db, tmp_path, monkeypatch, "run_third"), "run_third")
    bot.layout.tick(force=True)                                             # D-13: Reviews (3)
    db.update_approval_decision("run_third", "rejected")
    db.update_run("run_third", "rejected")
    bot.layout.tick(force=True)                                             # D-13: Reviews (2)
    bot._counted_due = True
    bot.layout.tick(force=True)                                             # QF-115's redraw
    bot._panel_screen[dash] = "cstat:"
    bot._dashboard_touched = time.time() - 3600
    bot.dashboard_idle_tick()                                               # back home by itself
    db.set_setting(bot.DASHBOARD_ASK_KEY, json.dumps({"text": None, "buttons": None, "at": time.time()}))
    bot.layout.tick(force=True)                                             # asked by another process
    edits = [(m, d) for m, d in fake.calls if m.startswith("editMessage") and d.get("message_id") == dash]
    assert len(edits) >= 3, [m for m, _ in fake.calls]
    assert _bare_dashboard_edits(fake, dash) == []
    assert "creviews:" in _callbacks(fake, dash)


def test_the_review_panels_input_notice_in_the_dashboard_keeps_a_way_home(db, tmp_path, monkeypatch):
    """The other path that drew the dashboard with no buttons at all (review_panel._sync_input: "/ask is no longer
    waiting for your text…", show_dashboard(text, None)): it now carries 🏠 Dashboard."""
    bot, fake, dash, _ = _startup_home(db, tmp_path, monkeypatch)
    view = {"run": "run_nazca", "revision": 1, "face": "card", "prompt": "edit"}
    view["input"] = {**view, "user": "7"}
    view["input_until"] = bot.review.clock() + 600
    bot._awaiting = ("ask", bot.review.clock() + 600)
    fake.calls.clear()
    bot.review._sync_input(view)
    assert "no longer waiting for your text" in fake.messages[dash]["text"]
    assert _bare_dashboard_edits(fake, dash) == []
    assert _callbacks(fake, dash) == ["cdash:"]
