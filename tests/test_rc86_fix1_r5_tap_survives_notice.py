"""rc86 bot fixes 1, fix round 1, R5: a tap is dispatched even when the A20 notice cannot be drawn.

A20 says on the dashboard that a bare /issue or /ask stopped waiting when a button on another panel is tapped. That
draw ran before the tap was dispatched, unguarded: with the dashboard's edit failing (a timeout), the tap itself was
lost: not dispatched, not answered, no audit row (review experiment S1, with an Approve & post tap). The notice is
now best effort: the wait ends, the tap is dispatched 1 of 1 and written."""
import pytest

from tests.test_rc86_a19_authorise_first import _rig, _rows


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def test_a_review_tap_is_dispatched_when_the_dashboard_cannot_be_drawn(db, monkeypatch, caplog):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    reviewed = []
    monkeypatch.setattr(bot.review, "tap", lambda cq, handler: reviewed.append(cq["data"]))
    say(text="/issue")
    assert bot._awaiting and bot._awaiting[0] == "issue"

    def broken(*a, **k):
        raise RuntimeError("Telegram editMessageText failed: timed out")
    monkeypatch.setattr(bot, "show_dashboard", broken)
    rows = len(_rows(db))
    tap("v2.ok:1:0.s.x", mid=4242)                                      # Approve & post, on the review panel
    assert reviewed == ["v2.ok:1:0.s.x"]                                # dispatched 1 of 1 (the tip: 0)
    assert _rows(db)[rows:] == [("callback_query", "v2.ok:1:0.s.x", "allowed")]
    assert bot._awaiting is None                                      # the wait still ended
    assert any("stopped waiting for text" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


def test_with_a_working_dashboard_the_notice_is_drawn_and_the_tap_dispatched(db, monkeypatch):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    reviewed = []
    monkeypatch.setattr(bot.review, "tap", lambda cq, handler: reviewed.append(cq["data"]))
    say(text="/issue")
    tap("v2.ok:1:0.s.x", mid=4242)
    assert reviewed == ["v2.ok:1:0.s.x"]
    assert "/issue is no longer waiting for your text" in fake.messages[bot._current_panel(dash)]["text"]
