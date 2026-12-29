"""rc86 bot fixes 1, A11: Back from a screen a notification opened, and no Back that leads to its own screen.

rc84 item 2 made a screen opened from a notification item go back to that item ("← Notification"), the dashboard
showing again what it showed before. "Before" was read from the dashboard's path, and a job's card or an action's
answer is no step of the path (fetchimages is not a screen): under one, the path still ended on an older screen, so
Back from the weekly digest redrew a topic's pictures (audit flow Z8). Also: Progress offered "← Progress", and a
Covers job started from its own card offered "← Covers" (the crawl's Backs that lead to the screen they are on).
The taps come through the bot's own poll loop."""
import json

import pytest

from src import config, notifications
from src.telegram_ui import answered_from
from tests import test_rc84_g1_details_back as back
from tests.test_rc84_g1_panel_audit import _polled
from tests.test_tg_g4_fix import SyncPool

PANEL = 101   # the pinned notifications panel


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _rig(db, monkeypatch):
    bot, fake, dash, item = back._setup(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    monkeypatch.setattr(bot, "_pages", lambda: SyncPool())
    return bot, fake, dash, item, _polled(bot, fake, monkeypatch)


def _buttons(fake, dash):
    rows = json.loads(fake.messages[dash]["reply_markup"])["inline_keyboard"]
    return [(b["text"], b.get("callback_data")) for row in rows for b in row]


def test_back_from_a_panel_opened_screen_never_redraws_a_screen_the_dashboard_was_not_showing(db, monkeypatch):
    """Audit flow Z8: a topic's pictures, then a fetch (a job's card over them), then a screen from the panel."""
    bot, fake, dash, item, tap = _rig(db, monkeypatch)
    for screen in ("cimages:", "ccov:x"):
        tap(screen, dash, back.handler)
    tap("fetchimages:x", dash, back.handler)                          # a job owns the navigator: no step of the path
    mid = bot._current_panel(dash)
    assert bot._panel_trail[mid][-1] == "ccov:x" and bot._panel_screen[mid] == "fetchimages:x"
    tap(f"n:{item['id']}:{notifications.action_ref({'callback_data': 'chist:r'})}", PANEL, back.handler)
    assert fake.messages[dash]["text"] == "<b>screen chist:r</b>"
    assert ("← Notification", f"n:{item['id']}") in _buttons(fake, dash)      # the intent of rc84 item 2, kept
    notifications.set_view(db)                                        # meanwhile the panel went back to its list
    tap(f"n:{item['id']}", dash, back.handler)                        # ← Notification
    assert notifications.view(db).get("item") == item["id"]           # the notification, open again
    assert fake.messages[dash]["text"] == "<b>screen cdash:</b>"      # base: "<b>screen imagehelp:x</b>"
    assert bot._panel_trail[mid] == ["cdash:"] and bot._panel_screen[mid] == "cdash:"


def test_progress_does_not_offer_a_back_to_progress(db, monkeypatch):
    bot, fake, dash, item, tap = _rig(db, monkeypatch)
    tap("cdash:", dash, back.handler)
    tap("cprog:", dash, lambda action, args: "⏳ <b>Progress</b>\nStep 2 of 5")
    assert fake.messages[dash]["text"].startswith("⏳ <b>Progress</b>")
    assert _buttons(fake, dash) == [("🏠 Home", "cdash:")]         # base: "← Progress" (cprog:) beside it


def test_a_job_started_from_its_own_card_does_not_offer_a_back_to_itself(db, monkeypatch):
    bot, fake, dash, item, tap = _rig(db, monkeypatch)

    def covers(action, args):
        raise RuntimeError("the cover could not be drawn")
    tap("cdash:", dash, back.handler)
    tap("ccov:", dash, covers)
    tap("ccov:", dash, covers)                                        # Try again, or the same button twice
    assert "Covers" in fake.messages[dash]["text"]
    backs = [(text, data) for text, data in _buttons(fake, dash) if text.startswith("←")]
    assert backs == [("← Pictures", "cimages:")]                       # base: ("← Covers", "ccov:")


def test_an_answers_back_is_never_the_screen_being_drawn():
    assert answered_from(["cdash:", "cprog:"], "cprog:") is None
    assert answered_from(["cdash:", "cposts:", "cprog:"], "cprog:") == "cposts:"
    assert answered_from(["cdash:", "cposts:", "cpost:5", "postnowask:5"], "postnow:5") == "cpost:5"   # as before
