"""New words for a carousel's slides hold it as the message arrives (rc102), not when their check gets its turn: with
both workers busy, a full queue, a cancelled job or a restart, the slides that were called wrong could post meanwhile.
The bot, its two workers, its job queue and its command handler are the real ones; only Telegram is a stand-in."""
import threading
import time
from types import SimpleNamespace

import pytest

from src import config, slide_fix
from tests import test_rc102_slide_fix as fix
from tests.test_qf81_lazy_carousels import TUE, _slot
from tests.test_rc102_slide_fix import RIGHT, carousel, handler, words
from tests.test_ui01e_review_panel import clean_chat as clean_chat
from tests.test_ui01e_review_panel import make_bot

coord, world = fix.coord, fix.world


@pytest.fixture
def chat(world, monkeypatch):
    c, db = world, world.db
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot.show_dashboard("🏛️ <b>Home</b>", [[]])
    free, handle, key = threading.Event(), handler(c), db.run_key("r1")

    def send(text=f"slide 4: {RIGHT}"):
        slide_fix.ask(db, "r1", TUE)
        bot._awaiting = (slide_fix.WAIT, time.time() + 60, str(key))
        fake.next_id += 1
        bot._process_update({"update_id": fake.next_id, "message": {
            "message_id": fake.next_id, "text": text, "chat": {"id": 100}, "from": {"id": 7},
            "date": int(time.time())}}, handle)

    def busy():
        for n in range(2):
            bot.jobs.submit(bot._background(), f"Job {n}", lambda: free.wait(60), lambda job, result: True)

    def done():
        free.set()
        for _ in range(600):
            if not bot.jobs.active:
                return
            threading.Event().wait(0.05)   # time.sleep is a stand-in here
        raise AssertionError("the jobs did not end")

    def shown():
        message = fake.messages[int(db.get_setting("telegram_dashboard_id"))]
        return str(message.get("text") or message.get("rich_message"))
    yield SimpleNamespace(c=c, bot=bot, send=send, busy=busy, done=done, shown=shown)
    free.set()


def held_and_silent(c):
    assert slide_fix.is_held(carousel(c))
    _slot(c, TUE)
    assert [run for run, *_ in c.posted] == ["r2"]


def test_with_both_workers_busy_it_is_held_at_once_and_checked_when_one_is_free(chat):
    c = chat.c
    chat.busy()
    chat.send()
    assert c.checked == [] and slide_fix.new(c.db, c.db.get_run("r1"))["status"] == "open"
    held_and_silent(c)                                                 # its slot comes while the check waits
    slide_fix.resume(c)
    assert not any("not saved" in a for a in c.alerts)                 # it waits for its turn, it is not lost
    chat.done()
    now = slide_fix.new(c.db, c.db.get_run("r1"))
    assert (now["status"], now["cards"][3]["body"]) == ("drawing", RIGHT) and slide_fix.is_held(carousel(c))


def test_with_a_full_queue_it_is_held_and_the_answer_says_so(chat, monkeypatch):
    c = chat.c
    with monkeypatch.context() as m:
        m.setattr(chat.bot.jobs, "active", {str(n): ({"id": str(n), "resource": "", "title": "x", "state": "queued"},
                                                     threading.Event()) for n in range(12)})
        chat.send()
        assert "queue is full" in chat.shown() and slide_fix.STOPPED in chat.shown()
    assert c.checked == []
    held_and_silent(c)


def test_a_waiting_check_that_is_cancelled_leaves_it_held(chat):
    c = chat.c
    chat.busy()
    chat.send()
    job = next(j for j, _event in chat.bot.jobs.active.values() if j["resource"].startswith("v2.slideset"))
    assert chat.bot.jobs.cancel(job["id"])
    chat.done()
    assert c.checked == [] and "The carousel stays held" in chat.shown()
    held_and_silent(c)


def test_a_restart_while_the_check_waits_leaves_it_held_and_says_that_the_words_are_lost(chat, monkeypatch):
    c = chat.c
    chat.busy()
    chat.send()
    monkeypatch.setattr(slide_fix, "THIS_START", "the next process")
    slide_fix.resume(c)
    slide_fix.resume(c)
    assert sum("your new words were not saved" in a for a in c.alerts) == 1
    held_and_silent(c)


def test_the_old_slides_kept_while_the_check_waits_are_not_held_again(chat):
    c = chat.c
    chat.busy()
    chat.send()
    assert fix.keep(c).startswith("↩️")
    chat.done()
    assert carousel(c)["status"] == "waiting" and c.checked == [] and slide_fix.NOT_SAVED in chat.shown()
    assert words(c) != RIGHT


def test_a_database_that_cannot_hold_it_never_says_that_it_is_held(chat, monkeypatch):
    import sqlite3
    monkeypatch.setattr(slide_fix, "sent", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    chat.send()
    assert "the carousel is not held" in chat.shown() and carousel(chat.c)["status"] == "waiting"
