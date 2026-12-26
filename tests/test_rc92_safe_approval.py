"""rc92, "Safe approval": what one tap on Approve does, when it counts, and what an old button does.

On 23 December the card jumped to the next review as Approve was tapped, and the next review's Approve stood under the
finger. Now the approved card stays where it is, with a label where Approve stood and Undo under it; Approve counts only
on a card that has stood still for 3 seconds and with the number the bot gives out now; and a button this release does
not know does nothing. Telegram says neither when a tap was made nor what the finger was aiming at: each test names what
the bot can know (the button's own data, and when the tap arrived)."""
import json
import pathlib
import re
import sqlite3
import time
from datetime import UTC, datetime, timedelta

import pytest
import requests
from test_ui01e_review_panel import a_review, answers, caption, deliver, items, labels, make_bot, rows
from test_ui01e_review_panel import clean_chat as clean_chat

from src import config, notifications, review_panel, telegram_bot, telegram_ui
from src.review_panel import APPROVE, LABEL, UNDO
from src.telegram_bot import OLD_BUTTON, old_button

DECIDES = {APPROVE, "rvr", "rvg", "rve", "rvs", "rvn"}   # what may not stand on an approved card


@pytest.fixture(autouse=True)
def the_rule(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 10.0)
    monkeypatch.setattr(config, "REVIEW_APPROVE_UNDO_LEAD_MINUTES", 15.0)
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})
    monkeypatch.setattr(review_panel, "APPROVE_STILL_SECONDS", 3.0)
    monkeypatch.setattr(review_panel, "OTHER_STILL_SECONDS", 1.0)


class Chat:
    """A bot with its reviews delivered, a clock the test moves, and taps that carry the data of the button drawn (or
    the data given: what an older drawing, another device or a late tap carries)."""

    def __init__(self, db, tmp_path, monkeypatch, *runs, **review):
        self.db, self.start, self.ahead, self.taps = db, time.time(), 0.0, 0
        self.bot, self.fake = make_bot(db, monkeypatch)
        self.bot.review.clock = self.now
        self.commands = []
        for n, run in enumerate(runs):
            root, payload = a_review(db, tmp_path, monkeypatch, run, **review)
            deliver(self.bot, db, root, payload, run, closes=time.time() + 40_000 + n * 1000, open_=False)
        for run in reversed(runs):   # every review's files are with Telegram, and the first one is open
            self.bot.review.prepare(run)
        self.bot.review.open(runs[0])
        self.mid = self.bot.review.board()
        self.bot._chat_moved_at = 0.0
        db.set_setting(review_panel.CHAT_MOVED, "0")
        self.fake.calls.clear()

    def now(self):
        return self.start + self.ahead   # it stands until the test moves it, however slow the computer is

    def after(self, seconds):
        self.ahead += seconds
        return self

    def data(self, code, mid=None):
        return next(b["callback_data"] for row in rows(self.fake, mid or self.mid) for b in row
                    if b.get("callback_data", "").partition(":")[0] == code)

    def tap(self, data, mid=None, received=None, handler=None):
        """`data`: a code (the button with it on the card) or a button's whole data."""
        self.taps += 1
        data = data if ":" in data else self.data(data)
        self.bot.review.tap({"id": f"t{self.taps}", "data": data, "from": {"id": 7, "first_name": "Op"},
                             "_received": self.now() if received is None else received,
                             "message": {"message_id": mid or self.mid, "chat": {"id": 100}}},
                            handler or self.handler)
        return answers(self.fake)[-1]

    def handler(self, command, args):
        self.commands.append((command, args))
        return "⏹ Booking cancelled."

    def decision(self, run):
        return (self.db.get_approval(run) or {})["decision"]

    def codes(self, mid=None):
        return [[b.get("callback_data", "").partition(":")[0] for b in row] for row in rows(self.fake, mid or self.mid)]

    def drawn(self):
        return [m for m, _ in self.fake.calls if m.startswith(("send", "editMessage", "delete"))]


@pytest.fixture
def chat(db, tmp_path, monkeypatch):
    return lambda *runs, **kw: Chat(db, tmp_path, monkeypatch, *runs, **kw)


def test_the_next_tap_is_answered_while_a_slow_page_still_opens(chat):
    """F12: one light consumer. By order, not the clock: the page's work cannot finish until the poll has returned."""
    import threading
    c = chat("one")
    checked, finished = threading.Event(), threading.Event()

    def slow(command, args):
        checked.wait(60)
        finished.set()
        return "status"
    c.handler = slow
    try:
        poll(c, "cstat:", f"{LABEL}:1")
        assert not finished.is_set() and "This is only a label." in answers(c.fake)
    finally:
        checked.set()
    c.bot.drain()


def book(db, run_id, minutes):
    due = datetime.now(UTC) + timedelta(minutes=minutes)
    db.update_run(run_id, "scheduled")
    return db.add_scheduled_post(run_id, "reel", due.isoformat(), [])


# ------------------------------------------------------------------------------------------------ 1 and 2: the card
def test_approve_rewrites_the_card_in_place_with_the_name_the_time_and_undo(chat, db):
    c = chat("one")
    name = db.run_name("one")
    assert rows(c.fake, c.mid)[2][0]["text"] == f"Approve & post · {name}"
    said = c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved" and said.startswith(f"Approved: {name}. Undo until ")
    text = caption(c.fake, c.mid)
    assert f"✅ Approved · {name}" in text and "Undo until " in text
    assert re.search(r"Goes out|Dry run: nothing is posted", text)
    assert "editMessageCaption" in c.drawn()
    assert not [m for m in c.drawn() if m.startswith(("send", "delete"))]   # no second message, no jump, nothing gone
    assert c.bot.review.board() == c.mid


@pytest.mark.parametrize("gate", [True, False])
def test_the_card_does_not_promise_a_post_the_voice_gate_stops(chat, monkeypatch, gate):
    monkeypatch.setattr(config, "VOICE_REQUIRE_LICENSED", gate)
    monkeypatch.setattr("src.voice_licence.overclaim_flag", lambda voice, short=False: "Voice: not licensed")
    c = chat("one")
    c.after(4).tap(APPROVE)
    assert ("It will not go out: its voice is not commercially licensed." in caption(c.fake, c.mid)) is gate


def test_what_stands_where_approve_stood_is_a_label_and_undo_stands_under_it(chat):
    c = chat("one")
    before = c.codes()
    c.after(4).tap(APPROVE)
    after = c.codes()
    assert before[2] == [APPROVE] and after[2] == [LABEL] and after[0] == [UNDO]
    assert len(after) == len(before)                                    # row for row: nothing moves up or down
    assert not DECIDES & {code for row in after for code in row}
    assert not telegram_ui.long_labels(rows(c.fake, c.mid))
    assert "only a label" in c.after(5).tap(LABEL) and c.decision("one") == "approved"


def test_the_next_reviews_approve_never_comes_under_the_finger(chat):
    c = chat("first", "second")
    c.after(4).tap(APPROVE)
    assert c.decision("first") == "approved" and c.bot.review.view()["run"] == "first"
    assert not DECIDES & {code for row in c.codes() for code in row}      # base: the second review with its Approve
    assert c.codes()[-1] == ["rvshow", "cdash"] and labels(c.fake, c.mid)[-1][0].startswith("Next: ")
    c.after(2).tap("rvshow")                                                 # only your tap opens it
    assert c.bot.review.view()["run"] == "second"
    c.after(0.3).tap(APPROVE)                                             # the double tap on Next
    assert c.decision("second") == "pending"
    c.after(3.1).tap(APPROVE)
    assert c.decision("second") == "approved"


def test_the_approve_button_names_every_episode_of_the_topic_bank_and_tells_any_two_apart():
    from src.db import name_within, short_title
    from src.review_panel import approve_label
    bank = json.loads((SRC / "data" / "topics" / "topic_bank.json").read_text(encoding="utf-8"))["topics"]
    names = [short_title(t["title"]) for t in bank]
    names += ["Nazca Lines", "Nazca Lines", "nazca lines", "Lost Labyrinth of Egypt", "Lost Labyrinth of Crete",
              "Llanfairpwllgwyngyllgogerychwyrndrobwll", "Llanfairpwllgwyngyllgogerych Station", "The",
              "天空之城的秘密"]
    assert len(names) > 40
    for i, one in enumerate(names):
        for j, two in enumerate(names):
            if i == j:
                continue
            def called(name):
                return lambda room: name_within(name, room)
            a = approve_label(called(one), str(100 + i), [called(two)])
            b = approve_label(called(two), str(100 + j), [called(one)])
            assert a.casefold() != b.casefold(), (a, b)
            for name, said in ((one, a), (two, b)):
                shown = said.removeprefix("Approve & post · ").removeprefix("Approve · ")
                assert said != shown and len(said) <= telegram_ui.BUTTON_LIMIT, said
                assert shown.rstrip("…")[:8].split(" #")[0] in name, (name, said)   # the episode's own words


def test_two_waiting_episodes_of_one_name_carry_their_run_numbers(chat, db, monkeypatch):
    c = chat("one", "two")
    name = db.run_name("one")
    monkeypatch.setattr(db, "run_name_within", lambda run_id, room: name[:room])   # two topics of one place
    said = set()
    for run in ("one", "two"):
        c.bot.review.open(run)
        said.add(rows(c.fake, c.bot.review.board())[2][0]["text"])
    assert said == {f"Approve · {name} #{db.run_key(run)}" for run in ("one", "two")}


def test_a_double_tap_on_approve_approves_once_and_undoes_nothing(chat, db):
    c = chat("one")
    approve = c.after(4).data(APPROVE)
    c.tap(approve)
    stamp = db.get_approval("one")["decision_timestamp"]
    assert c.after(0.2).tap(approve).startswith("Already approved")       # sent before the edit reached the phone
    assert c.after(0.2).tap(LABEL).startswith("This is only a label")     # sent after it
    assert c.after(0.2).tap(UNDO) == review_panel.JUST_MOVED              # the card's height changed: Undo was hit
    assert db.get_approval("one")["decision_timestamp"] == stamp and c.decision("one") == "approved"
    assert len(items(db, "posted:one")) == 1


def test_late_taps_on_the_buttons_that_stood_on_the_review_change_nothing(chat):
    c = chat("one")
    late = [c.data(code) for code in ("rvr", "rvg", "rve")]
    c.after(4).tap(APPROVE)
    for data in late:
        assert c.after(2).tap(data).startswith("Already approved") and c.bot.review.view().get("face") is None
    assert c.decision("one") == "approved" and c.codes()[0] == [UNDO]


# ------------------------------------------------------------------------------------------------ 3: standing still
def test_approve_counts_only_after_three_seconds_and_the_card_says_so(chat):
    c = chat("one")
    assert c.after(2).tap(APPROVE) == review_panel.NOT_YET_MOVED
    assert c.decision("one") == "pending" and "Not approved yet" in caption(c.fake, c.mid)
    drawn = len(c.drawn())
    c.after(1).tap(APPROVE)
    c.after(1).tap(APPROVE)
    assert c.decision("one") == "pending" and len(c.drawn()) == drawn     # said already: the wait is not begun again
    c.after(1.5).tap(APPROVE)                                             # 3.5 s after the card last changed
    assert c.decision("one") == "approved"


def test_a_clock_set_back_costs_one_tap_and_never_blocks_the_card(chat):
    c = chat("one")
    c.after(3600).bot.review.draw()
    c.after(-3600 + 10).tap(APPROVE)
    assert c.decision("one") == "pending"
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved"


def test_a_tap_is_judged_by_when_it_arrived_not_by_when_its_turn_came(chat):
    c = chat("one")
    arrived = c.after(1).now()
    c.after(20).tap(APPROVE, received=arrived)                            # the bot was busy for 20 seconds
    assert c.decision("one") == "pending"


@pytest.mark.parametrize("method, data, moved", [
    ("sendMessage", {}, True), ("sendVideo", {}, True), ("deleteMessage", {}, True), ("deleteMessages", {}, True),
    ("editMessageText", {"message_id": 10 ** 6}, True),     # below the card: it may grow and push the card up
    ("editMessageText", {"message_id": 1}, False),          # above it: the apps keep the card where it is
    ("sendChatAction", {}, False), ("answerCallbackQuery", {}, False), ("getUpdates", {}, False)])
def test_a_message_that_moves_the_chat_starts_the_wait_again(chat, monkeypatch, method, data, moved):
    c = chat("one")
    monkeypatch.setattr(telegram_bot, "time", type("T", (), {"time": staticmethod(c.now)}))
    c.after(10)
    c.bot._chat_moved(method, data)
    monkeypatch.undo()
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(review_panel, "APPROVE_STILL_SECONDS", 3.0)
    monkeypatch.setattr(telegram_bot, "_post", c.fake.post)
    monkeypatch.setattr(c.bot, "_queue_navigation", lambda work: work() or True)
    c.after(1).tap(APPROVE)
    assert (c.decision("one") == "pending") is moved


def test_the_bots_own_requests_report_what_moved(db, monkeypatch):
    bot = telegram_bot.TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    monkeypatch.setattr(telegram_bot, "_post", lambda *a, **k: type("R", (), {
        "ok": True, "status_code": 200, "headers": {"content-type": "application/json"},
        "json": lambda self: {"ok": True, "result": {"message_id": 5}}})())
    bot._api("sendMessage", data={"chat_id": "100", "text": "x"})
    assert time.time() - bot._chat_moved_at < 5


def a_worker(db, monkeypatch, answer=None, chat=False):
    """The bot of a run's own process: its own object on the same database, its requests through the real _api."""
    chats = telegram_bot._post

    def post(url, **kw):
        if chat:
            return chats(url, **kw)   # beside the bot, in its chat
        if answer is not None:
            return answer(url)
        return type("R", (), {"ok": True, "status_code": 200, "headers": {"content-type": "application/json"},
                              "json": lambda self: {"ok": True, "result": {"message_id": 10 ** 6}}})()
    monkeypatch.setattr(telegram_bot, "_post", post)
    return telegram_bot.TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})


def test_what_a_runs_own_process_sends_or_deletes_starts_the_wait_again_and_its_redraws_do_not(chat, db, monkeypatch):
    c = chat("one")
    worker = a_worker(db, monkeypatch, chat=True)
    drawn = c.data(APPROVE)
    sent = worker._api("sendMessage", data={"chat_id": "100", "text": "Progress"})["message_id"]
    c.ahead = time.time() - c.start + 1                                   # a second after it
    assert c.bot.review._still({}, c.now()) < 3
    assert APPROVE not in {code for row in c.codes() for code in row}     # rc93: Approve left before it arrived
    assert "Not approved" in c.tap(drawn) and c.decision("one") == "pending"
    db.set_setting(review_panel.CHAT_MOVED, "0")
    worker._api("editMessageText", data={"chat_id": "100", "message_id": sent, "text": "Step 2"})
    assert db.get_setting(review_panel.CHAT_MOVED) == "0"
    worker.delete_message(sent)
    assert float(db.get_setting(review_panel.CHAT_MOVED)) > c.start
    c.ahead = time.time() - c.start + 4
    c.tap(review_panel.WAKE)
    assert "Not approved" in c.after(1).tap(APPROVE) and c.decision("one") == "pending"
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved"


@pytest.mark.parametrize("lost", ["timeout", "502", "400"])
def test_a_send_whose_answer_was_lost_counts_as_a_move(db, monkeypatch, lost):
    def answer(url):
        if lost == "timeout":
            raise requests.Timeout("read timed out")
        return type("R", (), {"ok": False, "status_code": int(lost), "headers": {}})()
    worker = a_worker(db, monkeypatch, answer)
    with pytest.raises(RuntimeError):
        worker._api("sendMessage", data={"chat_id": "100", "text": "x"})
    assert bool(db.get_setting(review_panel.CHAT_MOVED)) is (lost != "400")   # a 400 was refused: nothing arrived


def test_a_time_that_cannot_be_noted_never_loses_telegrams_answer(db, monkeypatch):
    worker = a_worker(db, monkeypatch)

    def refuse(key, value):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(db, "set_setting", refuse)
    assert worker._api("sendMessage", data={"chat_id": "100", "text": "x"})["message_id"] == 10 ** 6


# ------------------------------------------------------------------------------------------------ 3: old taps
def poll(c, *taps, heard=None):
    """One getUpdates answer with these taps (their data as drawn), `heard`: when it came."""
    c.updates = getattr(c, "updates", 0)
    batch = []
    for data in taps:
        c.updates += 1
        batch.append({"update_id": c.updates, "callback_query": {
            "id": f"p{c.updates}", "data": data, "from": {"id": 7, "first_name": "Op"},
            "message": {"message_id": c.mid, "chat": {"id": 100}}}})
    real = c.fake._do
    c.fake._do = lambda method, data, numbers: batch if method == "getUpdates" else real(method, data, numbers)
    if heard is not None:
        c.bot._heard_at = heard
    c.bot.layout.start = lambda: None
    try:
        c.bot.poll_once(c.handler, timeout=0)
    finally:
        c.fake._do = real


def test_a_tap_from_before_a_restart_does_not_count_and_the_card_is_drawn_again(chat, db):
    c = chat("one")
    old = c.data(APPROVE)
    c.bot.review.clock = lambda: time.time() + 60                         # the card has long stood still
    poll(c, old)                                                          # the first answer a started bot gets
    assert c.decision("one") == "pending" and review_panel.NOT_YET_AWAY in answers(c.fake)
    assert "Not approved yet" in caption(c.fake, c.mid)
    new = c.data(APPROVE)
    assert new != old and new.split(":")[1] == old.split(":")[1]
    c.bot.review.clock = lambda: time.time()
    c.bot.review.draw()
    view = c.bot.review.view()
    c.bot.review._save({**view, "shown_at": time.time() - 4})
    poll(c, old)                                                          # the old one again, still late
    assert c.decision("one") == "pending"
    c.bot.review._save({**c.bot.review.view(), "shown_at": time.time() - 4})
    poll(c, new)
    assert c.decision("one") == "approved"


def test_a_silence_of_more_than_45_seconds_is_a_restart_and_a_long_poll_is_not(chat, db):
    c = chat("one")
    poll(c)
    number = c.bot.review.number()
    poll(c, heard=time.time() - 26)                                       # a quiet long poll
    assert c.bot.review.number() == number
    old = c.data(APPROVE)
    c.bot.review._save({**c.bot.review.view(), "shown_at": time.time() - 100})
    poll(c, old, heard=time.time() - 46)
    assert c.bot.review.number() != number and c.decision("one") == "pending"
    assert c.data(APPROVE).split(":")[2] == c.bot.review.number()         # drawn again with the number that counts


def test_a_number_that_could_not_be_saved_never_lets_an_old_tap_approve(chat, db, monkeypatch):
    c = chat("one")
    old = c.data(APPROVE)
    c.bot.review.clock = time.time
    c.bot.review._save({**c.bot.review.view(), "shown_at": time.time() - 100})
    real, refused = db.set_setting, []

    def setting(key, value):
        if key == review_panel.APPROVE_NUMBER and not refused:
            refused.append(key)
            raise sqlite3.OperationalError("database is locked")
        return real(key, value)
    monkeypatch.setattr(db, "set_setting", setting)
    with pytest.raises(sqlite3.OperationalError):
        poll(c, old)
    c.updates = 0                                                         # Telegram hands out the same update again
    poll(c, old)
    assert refused and c.decision("one") == "pending"


def test_reject_still_counts_after_a_restart(chat):
    c = chat("one")
    poll(c, c.data("rvr"))
    assert c.bot.review.view()["face"] == "reject"                        # the safe direction: it asks for the reason


def test_the_number_is_the_databases_so_any_process_reads_the_same(chat, db):
    c = chat("one")
    db.set_setting(review_panel.APPROVE_NUMBER, "abc123")
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "pending" and c.data(APPROVE).split(":")[2] == "abc123"
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved"


# ------------------------------------------------------------------------------------------------ order, two devices
def test_taps_out_of_order_do_the_safe_thing(chat):
    c = chat("one")
    approve = c.data(APPROVE)
    c.after(4).tap("rvr")                                                 # Reject was handled first
    assert c.after(4).tap(approve) == review_panel.CHANGED_REVIEW and c.decision("one") == "pending"
    c.tap("rvk")
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved"


def test_a_double_tap_on_reject_picks_no_reason(chat):
    c = chat("one")
    c.after(4).tap("rvr")
    assert c.after(0.3).tap("rvs") == review_panel.JUST_MOVED and c.decision("one") == "pending"
    c.after(1.2).tap("rvs")
    assert c.decision("one") == "rejected"


def test_two_devices(chat, db):
    c = chat("one")
    approve = c.data(APPROVE)
    c.after(4).tap(approve)                                               # the phone
    assert c.after(1.5).tap(approve).startswith("Already approved")       # the tablet still shows the review
    undo = c.data(UNDO)
    assert "undone" in c.after(5).tap(undo) and c.decision("one") == "pending"
    assert "nothing to undo" in c.after(1.5).tap(undo)                    # the other device's Undo
    assert c.decision("one") == "pending"
    assert c.after(0.2).tap(APPROVE) == review_panel.NOT_YET_MOVED        # Approve is back, and waits again
    revision = db.get_approval("one")["revision"]
    assert c.tap(approve) == review_panel.CHANGED_REVIEW                  # the approval before the Undo is not revived
    assert db.get_approval("one")["revision"] == revision and c.decision("one") == "pending"


# ------------------------------------------------------------------------------------------------ Telegram refuses
REFUSED = (400, "Bad Request: nope")


def test_an_edit_telegram_refuses_leaves_it_approved_and_is_drawn_later(chat):
    c = chat("one")
    approve = c.after(4).data(APPROVE)
    c.fake.says["editMessageCaption"] = REFUSED
    said = c.tap(approve)
    assert c.decision("one") == "approved" and "not redrawn yet; Undo is also in the notifications" in said
    assert c.codes()[2] == [APPROVE]                                      # Telegram still shows the review
    assert c.after(9).tap(approve).startswith("Already approved")
    assert c.after(9).tap(c.data("rvr")).startswith("Already approved")
    c.fake.says.clear()
    c.bot.review.tick(c.now())
    assert c.codes()[2] == [LABEL] and "Approved · " in caption(c.fake, c.mid)


def test_when_the_edits_are_refused_after_a_restart_two_new_messages_take_its_place(chat, db):
    c = chat("one")
    db.set_setting(review_panel.APPROVE_NUMBER, "abc123")                 # the bot started again
    c.fake.says["editMessageCaption"] = REFUSED
    old = c.data(APPROVE)
    assert c.after(20).tap(old) == review_panel.NOT_YET_AWAY and c.decision("one") == "pending"
    new = c.bot.review.board()
    assert new != c.mid and c.mid in c.fake.deleted
    assert c.after(4).tap(old, mid=c.mid) == review_panel.CHANGED_REVIEW and c.decision("one") == "pending"
    c.after(4).tap(c.data(APPROVE, new), mid=new)
    assert c.decision("one") == "approved"


@pytest.mark.parametrize("says", ["lost", (502, "Bad Gateway")])
def test_an_edit_whose_answer_was_lost_is_replaced_by_the_approved_card(chat, db, says):
    c = chat("one", "two")
    c.after(4)
    c.fake.says["editMessageCaption"] = [says] * 3
    c.tap(APPROVE)
    new = c.bot.review.board()
    assert c.decision("one") == "approved" and new != c.mid and c.mid in c.fake.deleted
    assert c.codes(new)[2] == [LABEL] and "Approved · " in caption(c.fake, new)
    assert not items(db, "review-lost:") and c.bot.review.view()["run"] == "one"


def test_an_undo_telegram_did_not_draw_is_drawn_at_a_later_round(chat, db):
    """The Undo counts and says so, but Telegram refused the drawing: the card said "Approved", with a dead Undo, of a
    review that waited, for as long as it stayed open."""
    c = chat("one")
    c.after(4).tap(APPROVE)
    for method in ("editMessageText", "editMessageCaption", "editMessageMedia"):
        c.fake.says[method] = (429, "Too Many Requests: retry after 40")
    assert "undone" in c.after(5).tap(UNDO) and c.decision("one") == "pending"
    c.after(20).bot.review.tick(c.now())                                  # still refused: it tries, nothing breaks
    assert c.decision("one") == "pending"
    c.fake.says.clear()
    c.after(60).bot.review.tick(c.now())
    board = c.bot.review.board()
    assert c.codes(board)[2] == [APPROVE] and "Approved" not in caption(c.fake, board)
    drawn = len(c.drawn())
    c.after(60).bot.review.tick(c.now())
    assert len(c.drawn()) == drawn                                        # and it is not drawn again and again
    c.after(4).tap(c.data(APPROVE, board), mid=board)
    assert c.decision("one") == "approved"


def followed(c, seconds):
    """The renderer's rounds (telegram_layout.tend_review): each minute, each second for a review followed closely. The
    seconds at which it asked Telegram to draw."""
    review, last, asked = c.bot.review, c.now(), []
    for second in range(1, seconds + 1):
        before, now = len(c.drawn()), c.after(1).now()
        if now - last >= 60 or review.follows_closely():
            last = now
            review.tick(now)
        asked += [second] * (len(c.drawn()) - before)
    return asked


@pytest.mark.parametrize(
    "method, wait, least",
    [("editMessageText", 150, 150), ("editMessageCaption", 40, 60), ("editMessageCaption", 150, 150)],
)
def test_a_refused_drawing_is_not_asked_for_each_second(chat, db, monkeypatch, method, wait, least):
    """A changed Approve number has the round look each second: Telegram is asked once a minute, or when it said. With
    the card refused after the Undo (its words), and with the Undo drawn and only the number old (its text)."""
    c = chat("one")
    c.after(4).tap(APPROVE)
    error = telegram_bot.TelegramRateLimited(method, wait)
    if method == "editMessageCaption":  # what _api makes of it
        error = telegram_bot.TelegramTransient(f"HTTP 429 Too Many Requests: retry after {wait}")
    asked, call = [], c.bot.review._call

    def refuse(name, data):
        if name != method:
            return call(name, data)
        asked.append(c.now())
        raise error

    monkeypatch.setattr(c.bot.review, "_call", refuse)
    c.after(5).tap(UNDO)
    db.set_setting(review_panel.APPROVE_NUMBER, "abc123")
    assert c.decision("one") == "pending" and c.bot.review.follows_closely()
    followed(c, 2 * least + 5)
    gaps = [b - a for a, b in zip(asked, asked[1:], strict=False)]
    assert gaps and min(gaps) >= least - 0.01, gaps
    monkeypatch.setattr(c.bot.review, "_call", call)
    followed(c, least + 1)
    assert c.codes(c.bot.review.board())[2] == [APPROVE]
    assert followed(c, 65) == []


def test_after_a_refused_undo_on_the_note_page_the_waiting_review_is_drawn(chat, db):
    """Not the page it was refused on, which says "Rejected" of a review that waits."""
    c = chat("one")
    c.after(4).tap("rvr")
    c.after(4).tap("rvs")
    assert c.decision("one") == "rejected" and c.bot.review.view()["face"] == "noted"
    board = c.bot.review.board()
    undo = c.data("rvu", board)
    for method in ("editMessageText", "editMessageCaption", "editMessageMedia"):
        c.fake.says[method] = (429, "Too Many Requests: retry after 40")
    c.after(5).tap(undo, mid=board)
    assert c.decision("one") == "pending" and c.bot.review.view()["face"] == "noted"
    c.fake.says.clear()
    followed(c, 61)
    board = c.bot.review.board()
    assert not c.bot.review.view().get("face") and c.codes(board)[2] == [APPROVE]
    assert "Rejected" not in caption(c.fake, board) + caption(c.fake, c.bot.review.view()["mid"])


def test_an_undo_on_a_card_that_was_just_sent_is_held_back_once_and_says_so(chat, db):
    """The end of a double tap: within a second of the new card. A second tap counts."""
    c = chat("one")
    approve = c.after(4).data(APPROVE)
    c.fake._gone(c.mid)
    c.tap(approve)
    new = c.bot.review.board()
    assert c.after(0.5).tap(c.data(UNDO, new), mid=new) == review_panel.JUST_MOVED
    assert c.decision("one") == "approved" and c.codes(new)[0] == [UNDO] and c.codes(new)[2] == [LABEL]
    assert "undone" in c.after(1).tap(c.data(UNDO, new), mid=new) and c.decision("one") == "pending"


def test_when_the_chat_moved_is_told_by_the_clock_the_taps_are_measured_with(chat, db):
    """CI, 26 December: the bot noted the new card by the computer's clock, the tap was measured by the review's. On a
    computer that took between eight and nine seconds the card counted as sent a moment before the Undo."""
    c = chat("one")
    c.after(4)
    c.bot._api("sendMessage", data={"chat_id": "100", "text": "x"})
    assert c.bot._chat_moved_at == c.now() == float(db.get_setting(review_panel.CHAT_MOVED))


def test_a_card_that_is_gone(chat, db):
    c = chat("one")
    approve = c.after(4).data(APPROVE)
    c.fake._gone(c.mid)                                                   # deleted by hand as the tap travels
    c.tap(approve)
    new = c.bot.review.board()
    assert c.decision("one") == "approved" and new != c.mid and c.codes(new)[2] == [LABEL]
    c.after(5).tap(c.data(UNDO, new), mid=new)
    approve = c.data(APPROVE, new)
    c.bot.review.close()                                                  # the review was left as the tap travelled
    assert "nothing was done" in c.after(5).tap(approve, mid=new) and c.decision("one") == "pending"


# ------------------------------------------------------------------------------------------------ Undo and the booking
def test_undo_stands_on_the_card_until_15_minutes_before_the_post(chat, db):
    c = chat("one")
    c.after(4).tap(APPROVE)
    post = book(db, "one", 120)
    c.bot.review.booked("one")                                            # the worker booked it
    due = datetime.fromisoformat(next(p["due_at"] for p in db.list_scheduled_posts(("pending",)))).timestamp()
    from src.local_time import show
    assert f"Goes out {show(due, '%a %d %b %H:%M %Z')}" in caption(c.fake, c.mid)
    assert re.search(rf"Undo until (\w+ )?{show(due - 900, '%H:%M %Z')}", caption(c.fake, c.mid))
    assert c.codes()[0] == [UNDO]
    undo = c.data(UNDO)
    c.after(106 * 60).bot.review.tick(c.now())                            # 14 minutes before it
    assert c.codes()[0] == [LABEL] and "Cancel on Posting works" in caption(c.fake, c.mid)
    assert "Nothing was undone" in c.after(2).tap(undo) and not c.commands
    c.ahead = 10
    c.tap(undo)
    assert c.commands == [("cancelpost", str(post))]


def test_a_label_of_nothing_says_only_that_it_is_a_label(chat):
    assert chat("one").tap(f"{LABEL}:") == "This is only a label."


def test_a_booking_taken_back_says_so_on_the_same_card(chat, db):
    c = chat("one")
    c.after(4).tap(APPROVE)
    book(db, "one", 120)
    c.bot.review.booked("one")

    def cancel(command, args):
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET status='cancelled'")
        return "⏹ Booking cancelled."
    c.after(3).tap(UNDO, handler=cancel)
    assert "Taken back · " in caption(c.fake, c.mid) and "Nothing goes out" in caption(c.fake, c.mid)
    assert not {UNDO, *DECIDES} & {code for row in c.codes() for code in row}


def taken_back(c, db):
    c.after(4).tap(APPROVE)
    book(db, "one", 120)
    c.bot.review.booked("one")

    def cancel(command, args):
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET status='cancelled' WHERE kind='reel'")
        return "⏹ Booking cancelled."
    c.after(3).tap(UNDO, handler=cancel)


@pytest.mark.parametrize("status", ["posting", "published", "unknown", "blocked", "run published",
                                    "run publishing", "run publish_unknown"])
def test_a_card_taken_back_never_says_nothing_goes_out_once_something_did_or_may(chat, db, status):
    c = chat("one")
    taken_back(c, db)
    assert "Nothing goes out" in caption(c.fake, c.mid)
    if status.startswith("run "):                                         # with no booking: Post for real
        db.update_run("one", status[4:])
    else:                                                                 # booked again, and its time came
        post = book(db, "one", 60)
        db.update_scheduled_post(post, status)
    c.after(100).bot.review.tick(c.now())
    text = caption(c.fake, c.mid)
    assert "Nothing goes out" not in text and "Taken back" not in text and c.codes()[0] == [LABEL]
    assert ("It went out" if status == "run published" else "Posting shows where it stands") in text


def test_a_card_taken_back_says_when_another_post_of_it_stays_booked(chat, db):
    c = chat("one")
    db.add_scheduled_post("one", "fb_text", (datetime.now(UTC) + timedelta(hours=9)).isoformat(), [])
    taken_back(c, db)
    assert "Its Reel does not go out. Posting shows what is still booked." in caption(c.fake, c.mid)
    assert "Nothing goes out" not in caption(c.fake, c.mid)


def test_an_undo_refused_because_the_reel_began_keeps_the_card_approved(chat, db):
    from src.posting_view import NOT_CANCELLED
    c = chat("one")
    c.after(4).tap(APPROVE)
    book(db, "one", 120)
    said = c.after(3).tap(UNDO, handler=lambda command, args: NOT_CANCELLED)
    assert said.startswith("⏹ Not cancelled") and "Approved · " in caption(c.fake, c.mid)


def test_the_undo_window_ends_on_the_card_and_nothing_jumps(chat, db):
    c = chat("one", "two")
    c.after(4).tap(APPROVE)
    c.after(660).bot.review.tick(c.now())
    assert c.codes()[0] == [LABEL] and "Goes out" not in caption(c.fake, c.mid)   # it no longer knows that
    c.after(400).bot.review.tick(c.now())
    assert c.bot.review.view()["run"] == "one"                            # "two" waits: no jump by itself


def test_a_card_whose_post_went_out_says_so(chat, db):
    c = chat("one", "two")
    c.after(4).tap(APPROVE)
    post = book(db, "one", 120)
    c.bot.review.booked("one")
    c.after(121 * 60)
    db.update_run("one", "published")
    db.update_scheduled_post(post, "published")
    c.bot.review.tick(c.now())
    assert "It went out" in caption(c.fake, c.mid) and c.codes()[0] == [LABEL]


def test_an_approval_undone_elsewhere_brings_the_review_back_on_the_card(chat, db):
    c = chat("one")
    c.after(4).tap(APPROVE)
    c.after(5).tap(f"rvua:{db.run_key('one')}")                           # from the notifications
    assert c.decision("one") == "pending" and c.codes()[2] == [APPROVE]
    c.after(4).tap(APPROVE)
    assert c.decision("one") == "approved" and c.codes()[0] == [UNDO]


def test_a_blocked_version_is_never_approved_by_an_older_button(chat, monkeypatch):
    c = chat("one")
    approve = c.data(APPROVE)
    monkeypatch.setattr("src.review_evidence.ReviewEvidence.hold", "A check blocks this version: Source files")
    assert c.after(4).tap(approve).startswith("Not approved. A check blocks this version")
    assert c.decision("one") == "pending"


# ------------------------------------------------------------------------------------------------ 4: old buttons
SRC = pathlib.Path(__file__).resolve().parents[1]
RC89 = set((SRC / "tests" / "fixtures" / "rc89_buttons.txt").read_text(encoding="utf-8").split())


def deliver_tap(c, data, mid=None):
    ran = []
    c.fake.calls.clear()
    c.bot._process_update({"update_id": 1, "callback_query": {
        "id": f"o{len(data)}{data[:20]}", "data": data, "from": {"id": 7, "first_name": "Op"},
        "message": {"message_id": mid or 9000, "chat": {"id": 100}}}}, lambda *a: ran.append(a) or "ran")
    c.bot.drain()
    return ran


@pytest.mark.parametrize("data", ["run:", "pause:", "resume:", "produce:3", "deploy:", "ask:x", "add:New topic",
                                  "v2.later:1", "v3:1", "expired:", "", "umore:",
                                  "qrender99999:1", "pstop:" + "9" * 19])
def test_an_unknown_button_does_nothing_and_opens_its_page(chat, data):
    c = chat("one")
    assert deliver_tap(c, data) == []                                     # base: "run:" started a run
    assert answers(c.fake) == [OLD_BUTTON]
    home = int(c.db.get_setting("telegram_dashboard_id"))
    assert "🏛" in c.fake.messages[home]["text"]


def test_an_old_approve_opens_its_review_and_approves_nothing(chat, db):
    c = chat("one", "two")
    c.after(60)
    for data in (f"rva:{db.run_key('two')}:0", f"approve:{db.run_key('two')}"):
        c.bot.review.open("one")
        assert deliver_tap(c, data, c.bot.review.board()) == [] and answers(c.fake) == [OLD_BUTTON]
        assert c.bot.review.view()["run"] == "two"
    assert c.decision("one") == c.decision("two") == "pending"


def test_an_old_button_on_a_notification_leaves_it_open(chat, db):
    c = chat("one")
    notifications.post(db, notifications.NEEDS, "old:1", "Something", "It waits.",
                       actions=[{"text": "Do it", "callback_data": "run:"}])
    item = items(db, "old:1")[0]
    c.bot._notifications_tap({"id": "n1", "data": f"n:{item['id']}:1", "from": {"id": 7},
                              "message": {"message_id": 1, "chat": {"id": 100}}}, c.handler)
    keyboard = notifications.render(db, time.time(), c.bot.layout._run_key)[1]
    verb = next(b["callback_data"] for row in keyboard for b in row if b["text"] == "Do it")
    c.bot._notifications_tap({"id": "n2", "data": verb, "from": {"id": 7},
                              "message": {"message_id": 1, "chat": {"id": 100}}}, c.handler)
    assert c.commands == [] and answers(c.fake)[-1] == OLD_BUTTON and items(db, "old:1")


def _drawn_codes() -> set[str]:
    """Every code a button is drawn with in the source, however the button is made."""
    found = set()
    for path in [SRC / "main.py", *(SRC / "src").rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        for pattern in (r"""callback_data['"]?\s*[:=]\s*f?['"]([a-z0-9.]+):""", r"""topic_callback\(['"]([a-z]+)""",
                        r"""(?:job_)?button\(\s*(?:db,\s*)?[^,()]*,?\s*f?['"]([a-z0-9]+):"""):
            found |= set(re.findall(pattern, text))
    return found


def test_every_button_drawn_is_known_and_no_typed_command_is_a_button():
    from src.telegram_commands import menu
    assert _drawn_codes() - telegram_ui.BUTTONS == set()
    assert len(_drawn_codes()) > 120                                      # the scan reads what it is meant to read
    typed = {m["command"] for m in menu()} & telegram_ui.BUTTONS
    assert typed == {"covers", "jobs"}                                    # both only show a page
    handled = (review_panel.REVIEW_ACTIONS | telegram_bot.PANEL_ACTIONS | telegram_bot.ONE_SHOT | telegram_bot.JOB_TAPS
               | telegram_bot.EDIT_IN_PLACE | telegram_bot.PROPOSAL_DECISIONS | telegram_bot.DELETE_FIRST)
    assert handled - telegram_ui.BUTTONS == set()


def test_every_rc89_button_is_known_or_old_and_every_new_code_starts_with_v2():
    from src.picture_card import today
    assert len(RC89) > 150
    # they open their review, or their pictures; the UNESCO browser's four: they open Ideas (rc93)
    assert {b for b in RC89 if old_button(b + ":1")} == telegram_bot.OLD_REVIEW | telegram_ui.OLD_IDEAS | {
        b for b in RC89 if today(b + ":1") != b + ":1"}
    assert {b for b in telegram_ui.BUTTONS - RC89 if not b.startswith("v2.")} == set()
    from src.telegram_commands import normalise_command
    assert not [b for b in telegram_ui.BUTTONS - RC89 if not normalise_command(b, "1")[0].startswith("v2.")]


# ------------------------------------------------------------------------------------------------ 5: refusals
def test_every_refusal_says_what_was_not_done(chat, db, monkeypatch):
    c = chat("one")
    key = db.run_key("one")
    said = [c.after(1).tap(APPROVE), c.after(5).tap(f"{APPROVE}:999:0:0"), c.tap(f"{APPROVE}::0:0"),
            c.tap(f"{UNDO}:{key}:0"), c.tap(f"rvs:{key}:pictures:0"), c.tap("rvshow:999"), c.tap("rvua:"),
            c.tap(f"{APPROVE}:{key}:{c.bot.review.number()}:ff"), review_panel.ReviewPanel.REFUSED,
            review_panel.JUST_MOVED, telegram_bot.OFFLINE_TAP, OLD_BUTTON]
    c.after(4).tap(APPROVE)
    said += [c.after(2).tap(f"rvr:{key}:0"), c.after(2).tap(f"{APPROVE}:{key}:0:0")]
    for words in said:
        assert re.search(r"\b([Nn]othing|[Nn]ot)\b", words), words
        assert len(words) <= 200 and words.count("\n") < 3, words
        assert not re.search(r"[Rr]un #?\d", words), words   # a name, never a run number
    assert c.decision("one") == "approved"


def test_the_undo_and_the_reminder_keep_the_ui01e_rules(chat, db):
    """The worker's side is untouched: it still waits out the Undo window of a decision made on this card."""
    c = chat("one")
    c.after(4).tap(APPROVE)
    assert telegram_bot.telegram_decision(db.get_approval("one"))
    assert items(db, "posted:one")[0]["actions"][0]["callback_data"] == f"rvua:{db.run_key('one')}"   # rc89 knows it
