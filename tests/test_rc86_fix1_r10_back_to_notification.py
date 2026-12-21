"""rc86 bot fixes 1, fix round 1, R10: what "← Notification" puts back on the navigator.

A11 sent "← Notification" to the Dashboard whenever the navigator's path did not end on the screen recorded as shown.
That is right under a job's card (the audit's case), and it also took Jobs, an action's answer drawn in place, a
photo set's sheet and a Post now's answer to the Dashboard (the review's table: 6 of 8 scenarios). The targets now:
Jobs -> Jobs; an answer drawn in place -> the screen its own ← names; a photo set's sheet (and a keep on it) ->
Photo sets; a Post now's answer -> the episode, never the question again; a plain screen -> itself; a job's card ->
the Dashboard (tests/test_rc86_a11_back_from_panel_screens.py, unchanged). The taps come through the poll loop."""
import pytest

from src import config, notifications
from tests import test_rc84_g1_details_back as back
from tests.test_rc84_g1_panel_audit import _polled
from tests.test_tg_g4_fix import SyncPool

PANEL = 101   # the pinned notifications panel
JOBS = "🧰 <b>Jobs</b>"


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _screen(callback):
    return f"<b>screen {callback}</b>"


# The reviewer's 8 scenarios: what the navigator showed (the taps that led there, from Posting) -> what ← puts back,
# and the path the navigator is left on
SCENARIOS = [
    ("the Jobs screen", ["cstat:", "jobs:"], JOBS, ["cdash:", "cposts:", "cstat:", "jobs:"]),
    ("a queue bump's answer", ["cq:", "qbump:1"], _screen("cposts:"), ["cdash:", "cposts:"]),
    ("a Pause's answer", ["cq:", "cpause:"], _screen("cposts:"), ["cdash:", "cposts:"]),
    ("a photo set's sheet", ["cimages:", "reviewpick:0", "review:~x"], _screen("reviewpick:0"),
     ["cdash:", "cposts:", "cimages:", "reviewpick:0"]),
    ("a keep on the sheet", ["cimages:", "reviewpick:0", "review:~x", "keep:~x:2"], _screen("reviewpick:0"),
     ["cdash:", "cposts:", "cimages:", "reviewpick:0"]),
    ("Posting", ["cposts:"], _screen("cposts:"), ["cdash:", "cposts:"]),
    ("an episode", ["cposts:", "cpost:5"], _screen("cpost:5"), ["cdash:", "cposts:", "cpost:5"]),
    ("a Post now's answer", ["cposts:", "cpost:5", "postnowask:5", "postnow:5"], _screen("cpost:5"),
     ["cdash:", "cposts:", "cpost:5"]),
]


@pytest.mark.parametrize("name, taps, put_back, path", SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_back_to_the_notification_puts_back(db, monkeypatch, name, taps, put_back, path):
    bot, fake, dash, item = back._setup(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    tap = _polled(bot, fake, monkeypatch)
    for data in taps:
        tap(data, dash, back.handler)
    mid = bot._current_panel(dash)
    tap(f"n:{item['id']}:{notifications.action_ref({'callback_data': 'chist:r'})}", PANEL, back.handler)
    assert fake.messages[dash]["text"] == _screen("chist:r")          # the item's screen, on the navigator
    notifications.set_view(db)                                        # meanwhile the panel went back to its list
    tap(f"n:{item['id']}", dash, back.handler)                        # ← Notification
    assert notifications.view(db).get("item") == item["id"]           # the notification, open again
    assert fake.messages[dash]["text"].startswith(put_back), fake.messages[dash]["text"][:60]
    assert bot._panel_trail[mid] == path and mid not in bot._panel_note


def test_none_of_the_table_s_eight_scenarios_is_put_back_on_the_dashboard():
    """The acceptance, counted: 8 scenarios, none put back on the Dashboard (the tip: 6 of 8)."""
    assert len(SCENARIOS) == 8 and not any("cdash:" in s[2] for s in SCENARIOS)
    assert [s[2] for s in SCENARIOS].count(_screen("cposts:")) == 3   # two answers over Posting, and Posting itself
