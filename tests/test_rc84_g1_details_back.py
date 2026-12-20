"""rc84 Group 1, item 2: a screen a notification item opened (its Details) goes back to that notification.

An item's Details (chist:<run>, and every other button that opens a screen: 🗓️ Posting, 📊 Status) is drawn in the
dashboard while the item stays open in the pinned panel. Its ← went to the dashboard's previous screen (← Posting,
← Review history), not to where Details was opened. Now, while the dashboard shows that screen, its ← is
"← Notification" (n:<item>): the item opens again in the panel and the dashboard shows what it showed before."""
import json

import pytest

from tests.test_ui01a_notifications_panel import make_bot, notes, tap

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def handler(action, args):
    return f"<b>screen {action}:{args}</b>", [[{"text": "🧰 Jobs", "callback_data": "jobs:"}]]


def _setup(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    db.set_setting("telegram_dashboard_id", "60")
    n = notes()
    n.post(db, n.NEEDS, "fail:r", "Run interrupted", "It stopped at step 3.",
           actions=[{"text": "Re-render", "callback_data": "rerender:r"},
                    {"text": "Details", "callback_data": "chist:r"}])
    bot.layout.ensure()
    dash = int(db.get_setting("telegram_dashboard_id"))
    mid = bot._current_panel(dash)
    bot._panel_trail[mid] = ["cdash:", "cposts:"]   # the dashboard showed Posting when Details was tapped
    bot._panel_screen[mid] = "cposts:"
    return bot, fake, dash, n.open_items(db)[0]


def _drawn(fake, dash):
    shown = fake.messages[dash]
    return shown["text"], json.loads(shown["reply_markup"])["inline_keyboard"]


def test_details_opened_from_a_notification_goes_back_to_it(db, monkeypatch):
    bot, fake, dash, item = _setup(db, monkeypatch)
    n = notes()
    tap(bot, f"n:{item['id']}:{n.action_ref({'callback_data': 'chist:r'})}", handler)
    text, rows = _drawn(fake, dash)
    assert text == "<b>screen chist:r</b>"
    assert rows[-1][0] == {"text": "← Notification", "callback_data": f"n:{item['id']}"}   # not ← Posting
    assert [b["text"] for b in rows[-1]][-1].startswith("🏠")


def test_tapping_back_opens_the_item_and_puts_the_dashboard_back(db, monkeypatch):
    bot, fake, dash, item = _setup(db, monkeypatch)
    n = notes()
    tap(bot, f"n:{item['id']}:{n.action_ref({'callback_data': 'chist:r'})}", handler)
    n.set_view(db)   # meanwhile the panel went back to its list
    bot._notifications_tap({"id": "back1", "from": {"id": 7}, "data": f"n:{item['id']}",
                            "message": {"message_id": dash, "chat": {"id": 100}}}, handler)
    assert n.view(db).get("item") == item["id"]                      # the notification, open again
    text, _rows = _drawn(fake, dash)
    assert text == "<b>screen cposts:</b>"                            # the dashboard as it was before Details
    mid = bot._current_panel(dash)
    assert bot._panel_trail[mid] == ["cdash:", "cposts:"] and mid not in bot._panel_note


def test_a_screen_opened_from_details_still_comes_back_to_details_then_the_item(db, monkeypatch):
    bot, fake, dash, item = _setup(db, monkeypatch)
    n = notes()
    tap(bot, f"n:{item['id']}:{n.action_ref({'callback_data': 'chist:r'})}", handler)
    mid = bot._current_panel(dash)
    from src.telegram_ui import step
    bot._panel_trail[mid] = step(bot._panel_trail[mid], "jobs:")     # Details › Jobs
    assert bot.back_for(dash, "jobs:") == "chist:r"
    bot._panel_trail[mid] = step(bot._panel_trail[mid], "chist:r")   # ← Review: Details again
    assert bot.back_for(dash, "chist:r") == f"n:{item['id']}"


def test_details_reached_by_the_dashboard_itself_keeps_its_own_back(db, monkeypatch):
    """Only the screen the item opened: Home, then the same screen by the dashboard's own buttons, goes back as
    before."""
    from src.telegram_ui import left_item_screen
    bot, fake, dash, item = _setup(db, monkeypatch)
    n = notes()
    tap(bot, f"n:{item['id']}:{n.action_ref({'callback_data': 'chist:r'})}", handler)
    mid = bot._current_panel(dash)
    opened = bot._panel_note[mid]["trail"]
    assert left_item_screen(["cdash:"], opened)
    assert not left_item_screen(opened + ["jobs:"], opened)
    bot._panel_note.pop(mid)
    bot._panel_trail[mid] = ["cdash:", "cposts:", "chist:r"]
    assert bot.back_for(dash, "chist:r") == "cposts:"


def test_an_item_s_action_is_not_a_screen_it_opened(db, monkeypatch):
    """Re-render runs; its answer is no screen to come back from."""
    bot, fake, dash, item = _setup(db, monkeypatch)
    n = notes()
    tap(bot, f"n:{item['id']}:{n.action_ref({'callback_data': 'rerender:r'})}", lambda a, t: "Re-render started.")
    assert bot._current_panel(dash) not in bot._panel_note
