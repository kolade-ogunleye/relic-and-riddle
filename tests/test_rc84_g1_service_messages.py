"""rc84 Group 1, item 8: Telegram's own service messages are never answered.

Changing the chat's auto-delete timer left a service line ("message_auto_delete_timer_changed"); the bot took it for
a message that answers nothing and drew "🤔 Type a command, or use the buttons." in the dashboard. A service
message carries no text, caption or media (telegram_bot.MESSAGE_CONTENT_KEYS); nobody typed it."""
import time

import pytest

from test_ui01d_operator_messages_leave import handler, make_bot, message

from src import config


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


SERVICE = [
    {"message_auto_delete_timer_changed": {"message_auto_delete_time": 86400}},
    {"new_chat_title": "Relic"},
    {"new_chat_members": [{"id": 9}]},
    {"left_chat_member": {"id": 9}},
    {"forum_topic_created": {"name": "Runs", "icon_color": 1}},
    {"video_chat_started": {}},
    {"chat_background_set": {"type": {"type": "fill"}}},
    {"write_access_allowed": {}},
]


@pytest.mark.parametrize("content", SERVICE)
def test_a_service_message_is_not_answered(db, monkeypatch, content):
    bot, fake, dash = make_bot(db, monkeypatch)
    home = fake.messages[dash]["text"]
    before = len(fake.calls)
    bot._process_update(message(601, **content), handler)
    assert fake.messages[dash]["text"] == home                     # the dashboard says nothing about it
    assert not [m for m, _ in fake.calls[before:] if m in ("sendMessage", "editMessageText")]
    assert 601 not in fake.deleted                                 # Telegram's line is left as Telegram wrote it


def test_a_late_service_message_is_not_said_to_be_unanswered(db, monkeypatch):
    """One that arrives with the backlog is not "1 message sent while the bot was off was not acted on"."""
    bot, fake, dash = make_bot(db, monkeypatch)
    home = fake.messages[dash]["text"]
    update = message(602, message_auto_delete_timer_changed={"message_auto_delete_time": 86400})
    update["message"]["date"] = int(time.time()) - 3600
    bot._process_update(update, handler)
    assert fake.messages[dash]["text"] == home and 602 not in fake.deleted


def test_a_typed_message_is_still_answered(db, monkeypatch):
    bot, fake, dash = make_bot(db, monkeypatch)
    bot._process_update(message(603, text="hello?"), handler)
    assert fake.messages[bot._current_panel(dash)]["text"].startswith("🤔 I can't use that")   # rc92: new words
    bot._process_update(message(604, sticker={"file_id": "s"}), handler)
    assert 604 in fake.deleted


def test_the_content_rule():
    from src.telegram_bot import service_message
    assert service_message({"message_id": 1, "chat": {"id": 1}, "date": 1, "pinned_message": {"message_id": 2}})
    assert not service_message({"message_id": 1, "text": "/status"})
    assert not service_message({"message_id": 1, "photo": [{"file_id": "p"}]})
    assert not service_message(None) and not service_message({})
