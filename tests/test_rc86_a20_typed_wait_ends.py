"""rc86 bot fixes 1, A20: a bare /issue (or /ask) stops waiting for text once anything else is done.

/issue with no text takes the operator's next message as the report, for 10 minutes. It kept waiting through any
other command or button: /issue, /status, then a line typed for something else was saved as a problem report. Now
another command or any button ends the wait; a tap on another panel, which leaves the prompt on the dashboard, says
there that the wait is over."""
import time

import pytest

from src import control
from tests.test_rc84_g1_panel_audit import _polled
from tests.test_tg_g4_fix import SyncPool
from tests.test_ui01d_operator_messages_leave import make_bot, message


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _rig(db, monkeypatch, tmp_path):
    bot, fake, dash = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    handle = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo,
                                          assets_dir=tmp_path / "assets")
    asked = []

    def handler(action, args):
        asked.append((action, args))
        return handle(action, args)
    mids = iter(range(5000, 6000))

    def say(text):
        bot._process_update(message(next(mids), text=text), handler)
    return bot, fake, dash, say, handler, asked


def _shown(bot, fake, dash):
    """The dashboard as it is now: it comes down under what was typed (rc92)."""
    return fake.messages[bot._current_panel(dash)]["text"]


def _reports(db, asked):
    return db.count_issues("open"), [a for a in asked if a[0] == "issue" and a[1].strip()]


def test_issue_then_another_command_then_text_saves_no_report(db, monkeypatch, tmp_path):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    say("/issue")
    say("the map label covers the pin")
    assert _reports(db, asked) == (1, [("issue", "the map label covers the pin")])   # as before: 1 saved
    say("/issue")
    assert bot._awaiting and bot._awaiting[0] == "issue"
    say("/status")
    assert bot._awaiting is None                                      # base: still waiting, for 10 minutes
    say("remember to check the cover tomorrow")
    assert _reports(db, asked)[0] == 1 and len(_reports(db, asked)[1]) == 1   # base: 2 reports
    assert _shown(bot, fake, dash).endswith(bot.UNANSWERED)       # the text is answered as text nothing asked for


def test_ask_stops_waiting_after_another_command(db, monkeypatch, tmp_path):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    say("/ask")
    say("/queue")
    say("how long is the next film")
    assert [a for a in asked if a[0] == "ask" and a[1].strip()] == []   # base: asked as the question


@pytest.mark.parametrize("data", ["cposts:", "cdash:"])
def test_a_navigator_button_ends_the_wait(db, monkeypatch, tmp_path, data):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    tap = _polled(bot, fake, monkeypatch)
    say("/issue")
    tap(data, dash, handler)
    assert bot._awaiting is None
    say("a line typed for something else")
    assert _reports(db, asked) == (0, [])                             # base: saved as the report


def test_a_button_on_another_panel_ends_the_wait_and_the_dashboard_says_so(db, monkeypatch, tmp_path):
    from src import notifications
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    notifications.post(db, notifications.INFO, "t:backup", "Backup done", "All files copied.")
    tap = _polled(bot, fake, monkeypatch)
    say("/issue")
    assert "Describe it now" in _shown(bot, fake, dash)
    tap("np:1", 101, handler)                                         # a tap on the notifications panel
    assert bot._awaiting is None
    assert "Describe it now" not in _shown(bot, fake, dash)       # the prompt is no longer true: it is gone
    assert "/issue is no longer waiting for your text" in _shown(bot, fake, dash)
    say("a line typed for something else")
    assert _reports(db, asked) == (0, [])


def test_the_wait_itself_and_a_new_bare_command_are_as_before(db, monkeypatch, tmp_path):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    say("/issue")
    say("/ask")                                                       # a bare /ask takes the wait over
    assert bot._awaiting[0] == "ask" and bot._awaiting[1] > time.time()
    say("/issue")
    say("/pause")                                                     # base: the wait went on
    assert bot._awaiting is None
