"""rc92, step 3 of the bot remodel: a typed word is answered under it, once; a command is always a command, also while
a page waits for words; and nothing typed is lost.

The clean chat's stand-in for Telegram gives message numbers as Telegram does: each new message, the operator's too,
has a higher one."""
import json
import time

import pytest

from src import config, control
from src import notifications as notes
from src.telegram_layout import panel_ids
from tests.test_tg_g4_fix import SyncPool
from tests.test_ui01e_review_panel import (
    a_review,
    caption,
    deliver,
    make_bot,
    tap,
)
from tests.test_ui01e_review_panel import (
    clean_chat as clean_chat,
)


@pytest.fixture
def rig(db, monkeypatch, tmp_path):
    """The bot with a review as the chat's last card, the real command handler, and what was run."""
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    for name, path in (("BANK", db.topic_bank_file), ("QUERIES", tmp_path / "image_queries.json")):
        monkeypatch.setattr(f"src.topic_proposer.{name}", path)   # /add writes here, never in the checkout
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot.show_dashboard("🏛️ <b>Home</b>", [[]])
    root, payload = a_review(db, tmp_path, monkeypatch, "r1")
    mid = deliver(bot, db, root, payload, "r1")
    real = control.make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=tmp_path / "assets")
    ran = []

    def handler(command, args):
        ran.append((command, args))
        if rig.broken:
            raise OSError("the disk is gone")
        return real(command, args)

    def say(text, **extra):
        fake.next_id += 1   # the operator's message takes the next number
        number = fake.next_id
        message = {"message_id": number, "text": text, "chat": {"id": 100}, "from": {"id": 7},
                   "date": int(bot.review.clock()), **extra}
        bot._process_update({"update_id": number, "message": message}, handler)
        return number
    rig = type("Rig", (), {"broken": False})()
    rig.db, rig.bot, rig.fake, rig.say, rig.ran, rig.review, rig.key = db, bot, fake, say, ran, mid, db.run_key("r1")
    return rig


def _navigator(rig):
    mid = int(rig.db.get_setting("telegram_dashboard_id"))
    shown = rig.fake.messages[mid]
    return mid, shown.get("text") or shown["rich_message"]


def _last_in_the_chat(rig):
    return max(m for m in rig.fake.messages if m not in rig.fake.deleted)


@pytest.mark.parametrize(("typed", "answer"), [
    ("/queue", "Queue"),                                       # done
    ("/requeu 27", "I don't know <code>/requeu</code>"),       # a command it does not know
    ("/photos 999", "Nothing was done"),                       # a topic that is not there
    ("/jobs", "Jobs"),
    ("what is this", "I can't use that, so nothing was done")])
def test_the_answer_stands_under_what_was_typed_and_only_there(rig, typed, answer):
    assert _navigator(rig)[0] < rig.review                     # the review's video stands below it
    number = rig.say(typed)
    mid, text = _navigator(rig)
    assert answer in text and mid > number > rig.review and mid == _last_in_the_chat(rig)
    shown = [t for m, t in ((m, str(d.get("text") or d.get("caption") or "")) for m, d in rig.fake.messages.items())
             if m not in rig.fake.deleted and answer in t]
    assert len(shown) == 1 and [m for m in rig.fake.messages if m > number] == [mid]   # no second answer elsewhere
    assert rig.review in rig.fake.deleted                      # and no video is left over it


def test_a_refused_command_stays_to_be_sent_again(rig):
    number = rig.say("/photos 999")
    assert number not in rig.fake.deleted and number in rig.bot.words_left()


@pytest.mark.parametrize("typed", [
    "/ask what is wrong with run 999?", "/queue bump 999", "/queue requeue 999", "/queue drop 999", "/queue undo",
    "/render 999", "/ideas research", "/covers 999", "/posts 999", "/photos 1 keep 99",
    "/photos subject 999 Something I typed", "/footage 999 | source: https://example.org/a | licence: CC BY 4.0"])
def test_a_command_refused_in_words_stays_too(rig, typed):
    """Review M2: only a refusal that was raised kept what was typed; most are an answer like any other."""
    number = rig.say(typed)
    assert number not in rig.fake.deleted and number in rig.bot.words_left()
    assert _navigator(rig)[0] > number                         # its answer stands under it


def test_a_duplicate_topic_stays_with_what_was_typed_for_it(rig):
    assert rig.say("/add The Same Topic") in rig.fake.deleted
    number = rig.say("/add The Same Topic")
    assert number not in rig.fake.deleted and number in rig.bot.words_left()


@pytest.mark.parametrize("typed", [
    "/queue", "/queue bump 2", "/queue drop 3", "/photos", "/photos 1", "/status", "/ideas", "/accounts", "/help",
    "/progress", "/analytics",
    "/reviews", "/reviews history", "/digest", "/music", "/pause", "/issue The label covers the pin",
    "/ask"])
def test_a_command_that_was_answered_leaves(rig, typed):
    number = rig.say(typed)
    assert number in rig.fake.deleted and number not in rig.bot.words_left()


def test_the_words_of_a_refusal_are_read_and_an_outcome_counts_before_them():
    assert notes.reads_refused(notes.Outcome("All good", done=False))
    assert not notes.reads_refused(notes.Outcome("⚠️ Nothing was done", done=True))
    assert not notes.reads_refused("📋 <b>Queue</b> · 3 ready\n\nNothing was made today.")   # its first lines only
    assert notes.reads_refused("There is no topic 999.")
    assert not notes.reads_refused("There is no other one.", prose=True)
    assert not notes.reads_refused(None)


@pytest.mark.parametrize("fails", [False, True])
def test_a_long_report_stays_until_it_was_saved(rig, fails):
    """/issue, /ask, /add run as a job: the words leave when it is done, never when it failed."""
    rig.broken = fails
    number = rig.say("/issue The label on the map covers the pin in the third scene")
    assert (number in rig.fake.deleted) != fails and (number in rig.bot.words_left()) == fails
    assert rig.db.count_issues("open") == (0 if fails else 1)


def test_an_answer_with_nothing_below_the_navigator_is_drawn_in_place(rig):
    rig.say("/queue")
    first = _navigator(rig)[0]
    rig.say("/posts")
    assert _navigator(rig)[0] == first and _last_in_the_chat(rig) == first


def test_a_tap_on_the_old_copy_still_finds_the_navigator(rig):
    old = _navigator(rig)[0]
    rig.say("/queue")
    new = _navigator(rig)[0]
    assert old in rig.fake.deleted and rig.bot._current_panel(old) == new
    from src.layout_repost import aliases
    assert aliases(rig.db)[old] == new                         # after a restart too
    assert rig.review not in panel_ids(rig.db) and rig.review in rig.fake.deleted   # the review was left: its video too


def test_a_tap_on_the_review_moves_nothing(rig):
    """Covers, opened from the review's own button, is drawn in place: nothing arrives under Approve."""
    at = _navigator(rig)[0]
    tap(rig.bot, f"ccov:{rig.key}", rig.review)
    assert _navigator(rig)[0] == at


def test_a_command_is_a_command_while_the_review_waits_for_words(rig):
    tap(rig.bot, f"rve:{rig.key}", rig.review)
    assert rig.bot.review.waiting_input("7")
    rig.say("/queue")
    assert ("qrefresh", "") in rig.ran or ("queue", "") in rig.ran
    said = "The review was waiting for your words. Nothing was sent to it. Open the review again to send them."
    assert said in _navigator(rig)[1]
    assert not rig.bot.review.waiting_input("7") and rig.db.get_approval("r1")["decision"] == "pending"
    rig.say("/status")                                         # said for each command, not left on every later page
    rig.say("/queue")
    assert "waiting for your words" not in _navigator(rig)[1]


def test_edit_text_takes_the_next_words_from_a_question_and_says_so(rig):
    rig.bot._awaiting = ("ask", rig.bot.review.clock() + 600)
    tap(rig.bot, f"rve:{rig.key}", rig.review)
    assert rig.bot._awaiting[0] == "rvin"
    assert "/ask is no longer waiting for your text: this page asks for it now." in caption(rig.fake, rig.review)


def test_a_command_is_a_command_while_a_question_waits(rig):
    rig.say("/ask")
    rig.say("/queue")
    assert rig.bot._awaiting is None
    assert "/ask was waiting for your words. Nothing was sent to it." in _navigator(rig)[1]
    assert not [a for a in rig.ran if a[0] == "ask" and a[1].strip()]


def test_a_text_the_bot_cannot_use_stays_in_the_chat(rig):
    number = rig.say("the map label covers the pin, and I typed a lot about it")
    assert number not in rig.fake.deleted and rig.bot.words_left() == [number]
    assert "Your words stay here" in _navigator(rig)[1]
    rig.bot.layout.repost.sweep(force=True, below=rig.fake.next_id + 1, depth=200)
    assert number not in rig.fake.deleted                      # the sweep of the gaps leaves it
    unknown = rig.say("/requeu 27")
    assert unknown not in rig.fake.deleted
    used = rig.say("/queue")
    assert used in rig.fake.deleted                            # answered: it leaves, as before
    rig.say("/clear")
    gone = {int(m) for method, d in rig.fake.calls if method == "deleteMessages" for m in json.loads(d["message_ids"])}
    assert {number, unknown} <= gone and rig.bot.words_left() == []


def test_words_a_changed_review_does_not_take_stay(rig):
    tap(rig.bot, f"rve:{rig.key}", rig.review)
    prompt = rig.bot.review.waiting_input("7")
    assert prompt
    with rig.db._conn() as conn:                               # decided elsewhere while the text was typed
        conn.execute("UPDATE approvals SET decision = 'rejected' WHERE run_id = 'r1'")
    number = rig.say("A caption I typed for ten minutes.")
    assert number not in rig.fake.deleted and number in rig.bot.words_left()


@pytest.mark.parametrize(("reply", "stays"), [("✅ Text updated.", False), ("⚠️ Not applied: not proven.", True)])
def test_an_edited_text_stays_until_it_was_taken(rig, monkeypatch, reply, stays):
    tap(rig.bot, f"rve:{rig.key}", rig.review)
    monkeypatch.setattr(rig.bot.review, "_edited", lambda handler, args: reply)
    monkeypatch.setattr(rig.bot.review, "_later", lambda work: work())
    monkeypatch.setattr(rig.bot.review, "_edit_beside", lambda run, revision, check: check())
    number = rig.say("A new caption.")
    assert (number not in rig.fake.deleted) == stays == (number in rig.bot.words_left())


@pytest.mark.parametrize("copied", [
    "🔴 LIVE BOT · posts for real\n\n📄 Current caption\nTap the text to copy it whole, edit it, then send it as a new "
    "message.\nThe caption itself.\n\n#dome", "📄 Current caption\nThe caption itself.\n\n#dome",
    "The caption itself.\n\n#dome"])
def test_a_caption_copied_with_the_lines_over_it_is_read_without_them(rig, monkeypatch, copied):
    """Review L1: the whole message was copied, and "LIVE BOT · posts for real" stood in the caption."""
    got = []
    tap(rig.bot, f"rve:{rig.key}", rig.review)
    monkeypatch.setattr(rig.bot.review, "_edited", lambda handler, args: got.append(args) or "✅ Text updated.")
    monkeypatch.setattr(rig.bot.review, "_later", lambda work: work())
    monkeypatch.setattr(rig.bot.review, "_edit_beside", lambda run, revision, check: check())
    rig.say(copied)
    assert got[0].partition(" ")[2] == "The caption itself.\n\n#dome"


def test_full_caption_is_one_text_to_copy(rig):
    """One tap on the code block copies the caption, and only it."""
    tap(rig.bot, f"rve:{rig.key}", rig.review)
    tap(rig.bot, f"rvf:{rig.key}", rig.review)
    sent = next(d["text"] for d in reversed(list(rig.fake.messages.values()))
                if "Current caption" in str(d.get("text")))
    assert sent.count("<pre>") == 1 and sent.endswith("</pre>") and "BOT" not in sent.partition("<pre>")[2]


def test_a_kept_message_that_is_changed_is_answered_and_not_acted_on(rig):
    """Review L2: Edit is the natural next step on a refused text, and nothing happened."""
    number = rig.say("the map label covers the pin")
    ran = len(rig.ran)

    def edit(message_id, user=7):
        rig.bot._process_update({"update_id": 90000 + message_id, "edited_message": {
            "message_id": message_id, "text": "/pause", "chat": {"id": 100}, "from": {"id": user},
            "date": int(time.time())}}, lambda *a: pytest.fail("acted on"))
    rig.say("/queue")
    edit(number + 500)                                         # not one that was kept
    edit(number, user=8)                                       # nor a stranger's
    assert "Queue" in _navigator(rig)[1]
    edit(number)
    assert "send it as a new message" in _navigator(rig)[1] and len(rig.ran) == ran + 1


def test_what_was_typed_while_the_bot_was_off_stays_and_is_said_on_the_card(rig):
    rig.fake.next_id += 1
    number = rig.fake.next_id
    rig.bot._process_update({"update_id": number, "message": {
        "message_id": number, "text": "/pause", "chat": {"id": 100}, "from": {"id": 7}, "date": time.time() - 9000}},
        lambda *a: pytest.fail("not replayed"))
    assert number not in rig.fake.deleted
    item = notes.open_item(rig.db, "typed-while-off")
    assert item["section"] == notes.INFO and "/pause" in item["body"]


def test_a_render_that_is_refused_later_is_answered_where_it_was_asked(rig):
    """The run worker finds out minutes later, in a process of its own: it asks the bot to draw the answer on the page
    the Render was asked on, unless the operator has gone on since."""
    started = time.time()
    rig.bot._dashboard_touched = started - 60
    words = "⛔ <b>Not started</b> · Red Snake\n\nIts pictures are not ready: 2 of 9 can be used."
    rig.bot.layout.take()
    rig.bot.answer_asked(words, [[]], started)
    assert not rig.bot.draw_asked_dashboard()                  # a review is open: nothing is drawn over it
    rig.say("/queue")                                          # left
    rig.bot._dashboard_touched = started - 60
    rig.bot.answer_asked(words, [[{"text": "🖼 Its pictures", "callback_data": "v2.pics:3"}]], started)
    assert rig.bot.draw_asked_dashboard() and "Its pictures are not ready" in _navigator(rig)[1]
    rig.bot.show_dashboard("📊 <b>Status</b>", [[]])
    rig.bot._dashboard_touched = started + 60                  # they opened another page meanwhile
    rig.bot.answer_asked(words, [[]], started)
    assert not rig.bot.draw_asked_dashboard() and "Status" in _navigator(rig)[1]
    assert not json.loads(rig.db.get_setting(rig.bot.DASHBOARD_ASK_KEY) or "null")


def test_the_refused_render_stands_on_the_card_too_and_rings_nothing(db):
    from src.notice_conditions import not_ready_text
    topic = {"id": "a", "title": "The Red Snake"}
    emoji, title, subject, body = notes.parse(not_ready_text(topic, "2 of 9 can be used"))
    said = notes.post(db, notes.NEEDS, "not-ready:a", title, body, emoji=emoji, subject=subject)
    assert not said["push"] and notes.open_item(db, "not-ready:a")["section"] == notes.INFO
    assert body == "Its pictures are not ready: 2 of 9 can be used. Nothing was made or spent; it stays in the queue."


def test_the_approve_rules_hold_when_the_navigator_comes_down(rig):
    """Step 1: a message under the review starts Approve's three seconds again."""
    rig.bot._chat_moved_at = 0.0
    monkey = rig.bot._api

    def moved(method, *a, **k):
        result = monkey(method, *a, **k)
        rig.bot._chat_moved(method, k.get("data") or {})
        return result
    rig.bot._api = moved
    rig.say("/queue")
    assert time.time() - rig.bot._chat_moved_at < 5
