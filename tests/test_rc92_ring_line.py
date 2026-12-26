"""rc92, phone test of 25 December 2026: a ring that was deleted after 8 seconds left nothing on the lock screen. The
line stays until its matter is opened, decided, put away or solved, or a newer ring replaces it; one stands at a
time."""
import json
import time
from datetime import UTC, datetime

import pytest

from src import config, notifications as notes
from src.local_time import show
from src.telegram_bot import TelegramTransient
from src.telegram_layout import ALERTS_KEY, RING_DONE, RING_KEY, RING_RENEW_SECONDS, Layout, alert_text
from tests.test_ui01b_dashboard_in_place import make_bot

HOUR = 3600.0


@pytest.fixture
def rig(db, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr("threading.Timer.start", lambda self: None)
    monkeypatch.setattr("src.notice_conditions.sync", lambda db_, now=None: None)   # only the matters named here
    bot, fake = make_bot(db, monkeypatch)
    clock = [1_800_000_000.0]
    bot.layout.clock = lambda: clock[0]

    def lines():
        """The ring lines that stand in the chat."""
        return [d["text"] for m, d in sorted(fake.messages.items())
                if m not in fake.deleted and "reply_markup" not in d and d["text"] != RING_DONE]

    def ring(key="fail:r1", title="Video stopped", subject="Petra", **k):
        k.setdefault("actions", [{"text": "Details", "callback_data": "chist:1"}])
        item = notes.post(db, notes.NEEDS, key, title, subject=subject, now=clock[0], **k)
        tick(61)
        return item["id"]

    def tick(seconds=1.0):
        clock[0] += seconds
        bot.layout.tick(force=True)

    def tap(data, message_id=None):
        bot._process_update({"callback_query": {"id": "q", "data": data, "from": {"id": 7}, "message": {
            "message_id": message_id or int(db.get_setting("telegram_dashboard_id") or 0) or 1, "chat": {"id": 100}}}},
            lambda *a: "Shown.")
        tick()
    tick()
    return type("Rig", (), {"db": db, "bot": bot, "fake": fake, "clock": clock, "lines": staticmethod(lines),
                            "ring": staticmethod(ring), "tick": staticmethod(tick), "tap": staticmethod(tap)})


def test_the_line_stays_while_nobody_looked(rig):
    rig.ring()
    for _ in range(3):
        rig.tick(5 * HOUR)
    assert rig.lines() == ["🔔 Video stopped · Petra"]
    sent = [d for d in rig.fake.sends() if "reply_markup" not in d]
    assert len(sent) == 1 and "disable_notification" not in sent[0]     # it rang, once


def test_opened_on_the_pinned_card(rig):
    item = rig.ring()
    rig.bot._audit_tap({"id": "q", "data": "n:999999", "from": {"id": 7}, "message": {"chat": {"id": 100}}})
    rig.tick()
    assert rig.lines()                                                  # another one's
    rig.bot._audit_tap({"id": "q", "data": f"n:{item}", "from": {"id": 7}, "message": {"chat": {"id": 100}}})
    rig.tick()
    assert rig.lines() == [] and not rig.db.get_setting(RING_KEY)
    assert notes.open_items(rig.db)                                     # the matter itself still stands on the card


def test_opened_from_home_or_typed(rig):
    rig.ring("no-video", "No video today", "", actions=[{"text": "📋 Queue", "callback_data": "qrefresh:"}])
    rig.tap("cposts:")
    assert rig.lines()                                                  # another page
    rig.tap("qrefresh:")
    assert rig.lines() == []
    rig.ring("preflight", "A backup is late", "", actions=[{"text": "📊 Status", "callback_data": "cstat:"}])
    assert rig.lines()
    rig.bot._typed_panel("cstat:")
    rig.tick()
    assert rig.lines() == []


def test_a_waiting_review_is_opened_or_decided_by_any_of_its_buttons(rig):
    for data in ("creviews:", "rvshow:", "rvp:55:2", "v2.ok:55:1"):
        rig.ring(notes.REVIEWS_KEY, "Review waiting", "Aswan", matter=data)
        assert rig.lines() == ["🔔 Review waiting · Aswan"]
        rig.bot._audit_tap({"id": "q", "data": data, "from": {"id": 7}, "message": {"chat": {"id": 100}}})
        rig.tick()
        assert rig.lines() == [], data


def test_a_page_number_is_not_a_run(rig, monkeypatch):
    monkeypatch.setattr(rig.db, "run_key", lambda run: "2")
    rig.ring(run="r2", actions=[])
    rig.bot._audit_tap({"id": "q", "data": "qpage:2", "from": {"id": 7}, "message": {"chat": {"id": 100}}})
    rig.tick()
    assert rig.lines()
    rig.bot._audit_tap({"id": "q", "data": "chist:2", "from": {"id": 7}, "message": {"chat": {"id": 100}}})
    rig.tick()
    assert rig.lines() == []


@pytest.mark.parametrize("state", [notes.RESOLVED, notes.DISMISSED, notes.HANDLED])
def test_solved_by_itself_or_dismissed(rig, state):
    rig.ring()
    notes.close_key(rig.db, "fail:r1", state)
    rig.tick()
    assert rig.lines() == []


def test_put_aside_with_later(rig):
    item = rig.ring()
    with rig.db._conn() as conn:
        conn.execute("UPDATE notifications SET parked_until = ? WHERE id = ?", (rig.clock[0] + HOUR, item))
    rig.tick()
    assert rig.lines() == []


def _day(rig, before=0.0):
    """The day of the tests' clock, as a line names it for a matter that rang on another day than today."""
    return show(datetime.fromtimestamp(rig.clock[0] - before, UTC), "%a")


def test_two_matters_stand_in_one_line_and_each_leaves_by_itself(rig):
    rig.ring(notes.REVIEWS_KEY, "Review waiting", "Aswan")
    rig.ring()
    assert rig.lines() == ["🔔 Video stopped · Petra, and 1 more"]
    rang = len(rig.fake.sends())
    notes.close_key(rig.db, "fail:r1")
    rig.tick()
    line, = rig.lines()                                                 # changed, no second ring; when it rang (rc97)
    assert line == f"🔔 {_day(rig)} · Review waiting · Aswan" and len(rig.fake.sends()) == rang
    notes.close_key(rig.db, notes.REVIEWS_KEY)
    rig.tick()
    assert rig.lines() == []


def test_a_matter_that_was_opened_is_not_named_by_the_next_ring(rig):
    first = rig.ring(notes.REVIEWS_KEY, "Review waiting", "Aswan")
    rig.bot._audit_tap({"id": "q", "data": f"n:{first}", "from": {"id": 7}, "message": {"chat": {"id": 100}}})
    rig.ring()
    assert rig.lines() == ["🔔 Video stopped · Petra"]
    rig.ring(notes.REVIEWS_KEY, "Review waiting", "Aswan", matter="closes soon")   # it rings again: it counts again
    assert rig.lines() == ["🔔 Review waiting · Aswan, and 1 more"]


@pytest.mark.parametrize("opened", [True, False])
def test_an_older_matter_rings_once(rig, opened):
    """rc97, phone, 26 December: a run failed and rang at 07:20; reviews rang at 12:39 and 13:26 and were opened. Each
    time their line then read "Production failed", as if it had failed again."""
    rig.ring(title="Production failed", subject="Sanxingdui Bronzes")
    assert rig.lines()[0].startswith("🔔 Production failed · Sanx")
    rang = notes.open_item(rig.db, "fail:r1")["pushed_at"]
    rig.tick(5 * HOUR)
    review = rig.ring(notes.REVIEWS_KEY, "Review waiting", "Aswan")
    assert rig.lines() == ["🔔 Review waiting · Aswan, and 1 more"]
    if opened:
        rig.bot._ring_opened(f"n:{review}")
    else:
        notes.close_key(rig.db, notes.REVIEWS_KEY)                      # it ended by itself: nobody looked yet
    rig.tick()
    if opened:
        assert rig.lines() == []                                        # it waits on the pinned card
        rig.tick(61)
        rig.ring("preflight", "No run could start", "")                 # and no later ring brings it back
        assert rig.lines() == ["🔔 No run could start"]
        return
    line, = rig.lines()
    assert line.startswith(f"🔔 {_day(rig, 5 * HOUR)} · Production failed · Sanx") and len(line) <= 40
    sent = [d["text"] for d in rig.fake.sends() if "reply_markup" not in d]
    assert len(sent) == 2 and "Production failed" not in sent[1]        # one ring each: the change makes no sound
    assert notes.open_item(rig.db, "fail:r1")["pushed_at"] == rang


def test_a_line_of_today_names_the_time_and_still_fits():
    item = {"id": 1, "title": "Production failed", "subject": "Sanxingdui Bronzes", "updated_at": 1.0}
    now = time.time()
    clock = show(datetime.fromtimestamp(now, UTC), "%H:%M")
    assert alert_text([item], 0, now) == f"🔔 {clock} · Production failed · Sanxingdu…"
    assert alert_text([item], 1, now) == f"🔔 {clock} · Production failed, and 1 more"
    assert alert_text([{**item, "alert": "⏰ Review closes 16:40 · Aswan"}], 0, now) == "⏰ Review closes 16:40 · Aswan"


def test_a_restart_in_between(rig):
    rig.ring()
    later = Layout(rig.bot)                                             # nothing of the first process's memory
    later.clock = lambda: rig.clock[0]
    later._started = True
    later.tick(force=True)
    assert len(rig.lines()) == 1
    notes.close_key(rig.db, "fail:r1")
    later.tick(force=True)
    assert rig.lines() == []


def test_it_is_sent_again_without_a_sound_while_telegram_still_deletes_it(rig):
    rig.ring()
    rig.tick(RING_RENEW_SECONDS)
    line, = rig.lines()                                                 # a newer message: it says when that rang
    assert line == f"🔔 {_day(rig, RING_RENEW_SECONDS)} · Video stopped · Petra"
    again = [d for d in rig.fake.sends() if "reply_markup" not in d]
    assert len(again) == 2 and again[1]["disable_notification"] == "true"
    # a release before this one takes the line away by its own list, after a step back
    due = json.loads(rig.db.get_setting(ALERTS_KEY))
    assert [a["id"] for a in due] == [json.loads(rig.db.get_setting(RING_KEY))["id"]]


def _refuses(rig, monkeypatch, error):
    real = rig.bot._api

    def api(method, timeout=30, **kw):
        if method == "deleteMessage" and error:
            raise error[0]
        return real(method, timeout, **kw)
    monkeypatch.setattr(rig.bot, "_api", api)


def test_a_line_telegram_no_longer_deletes_becomes_a_quiet_word(rig, monkeypatch):
    rig.ring()
    mid = json.loads(rig.db.get_setting(RING_KEY))["id"]
    _refuses(rig, monkeypatch, [RuntimeError("Telegram deleteMessage failed: HTTP 400 Bad Request: message can't be "
                                             "deleted for everyone")])
    notes.close_key(rig.db, "fail:r1")
    rig.tick()
    assert rig.lines() == [] and rig.fake.messages[mid]["text"] == RING_DONE
    calls = len(rig.fake.calls)
    rig.tick()
    assert [m for m, d in rig.fake.calls[calls:] if d.get("message_id") == mid] == []   # and is left alone


def test_a_busy_telegram_is_asked_again(rig, monkeypatch):
    rig.ring()
    error = [TelegramTransient("Telegram deleteMessage failed: HTTP 502")]
    _refuses(rig, monkeypatch, error)
    notes.close_key(rig.db, "fail:r1")
    rig.tick()
    assert len(rig.lines()) == 1
    error.clear()
    rig.tick()
    assert len(rig.lines()) == 1                                        # not at every second
    rig.tick(61)
    assert rig.lines() == []


def test_a_reminder_of_a_matter_that_was_opened_stands_too(rig):
    """Second review, 4: "Review closes" rang and was taken away in the same tick."""
    item = rig.ring(notes.REVIEWS_KEY, "Review waiting", "Aswan")
    rig.bot._ring_opened(f"n:{item}")
    rig.tick()
    assert rig.lines() == []
    with rig.db._conn() as conn:                                        # as ReviewPanel.remind asks for it
        conn.execute("UPDATE notifications SET push_pending = 1, alert = '⏰ Review closes 16:40 · Aswan'")
    rig.tick(61)
    rig.tick(300)
    assert rig.lines() == ["⏰ Review closes 16:40 · Aswan"]
    rig.bot._ring_opened(f"n:{item}")
    rig.tick()
    assert rig.lines() == []


@pytest.mark.parametrize("newer", [True, False])
def test_a_delete_that_failed_once_is_tried_again_beside_the_new_line(rig, monkeypatch, newer):
    """Second review, 5: two lines stood for up to 47 hours. Also when the line was only renewed."""
    rig.ring()
    error = [TelegramTransient("Telegram deleteMessage failed: timed out")]
    _refuses(rig, monkeypatch, error)
    if newer:
        rig.ring("preflight", "No run could start", "")
    else:
        rig.tick(RING_RENEW_SECONDS)
    assert len(rig.lines()) == 2
    rig.tick(61)
    assert len(rig.lines()) == 2                                        # still busy: kept on record
    error.clear()
    rig.tick(61)
    assert len(rig.lines()) == 1 and ("1 more" in rig.lines()[0]) == newer
    assert len(json.loads(rig.db.get_setting(ALERTS_KEY))) == 1


def test_clear_leaves_the_line_while_its_matter_is_open(rig):
    rig.ring()
    mid = json.loads(rig.db.get_setting(RING_KEY))["id"]
    assert mid in rig.bot.clear_protected()
    notes.close_key(rig.db, "fail:r1")
    assert mid not in rig.bot.clear_protected()


def test_the_line_says_which_bot_and_fits_the_lock_screen(rig, monkeypatch):
    from src.bot_identity import DEVELOPMENT_BOT_ID
    rig.bot.bot_token = DEVELOPMENT_BOT_ID + ":x"
    rig.ring(notes.REVIEWS_KEY, "Review waiting", "The Whispering Vault of Gol Gumbaz")
    rig.ring()
    (line,) = rig.lines()
    assert line == "🧪 TEST · 🔔 Video stopped · Petra, and 1 more"
