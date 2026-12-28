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


def rings_after_a_restart(c, monkeypatch):
    monkeypatch.setattr(slide_fix, "THIS_START", "the next process")
    slide_fix.resume(c)
    return any("your new words were not saved" in a for a in c.alerts)


def test_a_cancelled_check_or_a_full_queue_was_answered_so_a_restart_says_nothing(chat, monkeypatch):
    c = chat.c
    chat.busy()
    chat.send()
    job = next(j for j, _event in chat.bot.jobs.active.values() if j["resource"].startswith("v2.slideset"))
    chat.bot.jobs.cancel(job["id"])
    chat.done()
    with monkeypatch.context() as m:
        m.setattr(chat.bot.jobs, "active", {str(n): ({"id": str(n), "resource": "", "title": "x", "state": "queued"},
                                                     threading.Event()) for n in range(12)})
        chat.send()
    assert not rings_after_a_restart(c, monkeypatch) and slide_fix.is_held(carousel(c))


def test_one_of_two_waiting_messages_cancelled_a_restart_still_says_the_other_is_lost(chat, monkeypatch):
    c = chat.c
    chat.busy()
    chat.send()
    chat.send("slide 5: The fifth.")
    first = next(j for j, _event in chat.bot.jobs.active.values() if j["resource"].startswith("v2.slideset"))
    chat.bot._slides_answered(first["resource"].split(":")[1], first["id"])      # what its end does
    assert rings_after_a_restart(c, monkeypatch)


def test_a_full_queue_says_held_only_when_it_is(chat, monkeypatch):
    c = chat.c
    c.db.update_scheduled_post(carousel(c)["id"], "published")
    monkeypatch.setattr(chat.bot.jobs, "active", {str(n): ({"id": str(n), "resource": "", "title": "x",
                                                            "state": "queued"}, threading.Event()) for n in range(12)})
    chat.send()
    assert "queue is full" in chat.shown() and slide_fix.STOPPED not in chat.shown()


def test_words_saved_as_the_next_message_arrives_are_kept(world, monkeypatch):
    """Slide 4's words are saved between the next message's read and its write: they stay the open correction."""
    c = world
    slide_fix.sent(c.db, "r1")
    real, once = slide_fix._change, []

    def change(db, run_id, which, n, **fields):
        if fields == {"asked": slide_fix.THIS_START} and not once:
            once.append(1)
            once[0] = slide_fix.correct(c, "r1", f"slide 4: {RIGHT}")
        return real(db, run_id, which, n, **fields)
    monkeypatch.setattr(slide_fix, "_change", change)
    assert slide_fix.sent(c.db, "r1") and once[0].startswith("✅")
    now = slide_fix.new(c.db, c.db.get_run("r1"))
    assert (now["status"], now["cards"][3]["body"]) == ("drawing", RIGHT)
    assert slide_fix.correct(c, "r1", "slide 5: The fifth slide.").startswith("✅")
    cards = slide_fix.new(c.db, c.db.get_run("r1"))["cards"]
    assert (cards[3]["body"], cards[4]["body"]) == (RIGHT, "The fifth slide.")


@pytest.mark.parametrize("where", ["the hold", "the wait", "the answer too"])
def test_a_locked_database_is_answered_and_never_said_to_hold(chat, monkeypatch, where):
    import sqlite3

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    sent = []
    if where == "the hold":
        monkeypatch.setattr(slide_fix, "sent", locked)
    else:
        monkeypatch.setattr(chat.bot, "_page_wait", locked)
    if where == "the answer too":
        monkeypatch.setattr(chat.bot, "answer_typed", locked)
        real = chat.bot._api
        monkeypatch.setattr(chat.bot, "_api", lambda method, **k: sent.append(k.get("data", {}).get("text", ""))
                            or real(method, **k))
    chat.send()
    said = "\n".join(sent) if sent else chat.shown()
    assert "the database is busy" in said and "no carousel is held" in said and slide_fix.STOPPED not in said
    assert carousel(chat.c)["status"] == "waiting"
