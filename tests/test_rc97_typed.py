"""rc97 (phone, 26 December 2026): seven "/photos <topic> fetch" stood in the chat for hours, each refused because
Commons' search was too busy, and "the text commands that are not disappearing are cluttering the bot chat". A command
leaves as soon as it is read, whatever comes of it, and the answer that nothing was done gives its text back.
Plain words the bot could not use stay."""
import html
import json
import re
import time

import pytest

from src import notifications as notes
from src import telegram_images
from src.operator_jobs import Jobs, NotNow, final_refusal, refusal_of
from tests.test_rc92_replies import _navigator
from tests.test_rc92_replies import rig as rig
from tests.test_ui01e_review_panel import clean_chat as clean_chat

BUSY = "Commons' picture search is too busy just now. What was found is kept. Fetch again in about 10 minutes."


def _buttons(rig):
    shown = rig.fake.messages[_navigator(rig)[0]]
    keyboard = json.loads(shown["reply_markup"])["inline_keyboard"]
    return {b["text"]: b.get("callback_data") for row in keyboard for b in row}


def _tap(rig, data):
    rig.bot._process_update({"callback_query": {"id": "q", "data": data, "from": {"id": 7}, "message": {
        "message_id": _navigator(rig)[0], "chat": {"id": 100}}}}, lambda *a: "Shown.")


def _said(rig):
    """What the operator can read: the navigator, and every open message of the pinned card."""
    return html.unescape(_navigator(rig)[1] + " ".join(i["body"] for i in notes.open_items(rig.db)))


def _back(rig, typed):
    return f"<code>{typed}</code>" in _said(rig) and "You sent:" in _said(rig)


def _standing(rig, *numbers):
    return [n for n in numbers if n not in rig.fake.deleted]


@pytest.fixture
def fetch(monkeypatch):
    """What a Fetch meets."""
    met = []

    def fetch_images(db, assets_dir, ref):
        raise met[0]
    monkeypatch.setattr(telegram_images, "fetch_images", fetch_images)
    return met


def test_a_fetch_that_met_a_busy_service_leaves_and_offers_to_try_again(rig, fetch):
    fetch.append(NotNow(BUSY))
    typed = [rig.say(f"/photos {n} fetch") for n in (1, 2, 3)]
    assert _standing(rig, *typed) == [] and rig.bot.words_left() == []
    assert "too busy just now" in _navigator(rig)[1]
    assert _buttons(rig)["Try again"].startswith("fetchimages:")


@pytest.mark.parametrize("error", [ConnectionError("no route"), RuntimeError("boom")])
def test_a_job_that_failed_leaves(rig, fetch, error):
    fetch.append(error)
    assert _standing(rig, rig.say("/photos 1 fetch")) == [] and rig.bot.words_left() == []
    assert "Try again" in _buttons(rig)


def test_the_same_fetch_twice_is_answered_and_leaves(rig, monkeypatch):
    """The second was only logged: "Working…" stood there, and the command with it."""
    def submit(*a, **k):
        raise NotNow("A job for this item is already running; open /jobs")
    monkeypatch.setattr(rig.bot.jobs, "submit", submit)
    assert _standing(rig, rig.say("/photos 1 fetch")) == [] and rig.bot.words_left() == []
    assert "already running" in _navigator(rig)[1] and "Jobs" in _buttons(rig)


def test_a_busy_service_is_no_refusal_and_still_a_value_error():
    assert issubclass(NotNow, ValueError) and refusal_of(NotNow(BUSY)) == BUSY and not final_refusal(NotNow(BUSY))


def test_a_page_that_failed_can_be_opened_again_from_its_answer(rig):
    rig.broken = True
    assert _standing(rig, rig.say("/queue")) == [] and "Try again" in _buttons(rig)


def test_a_command_that_cannot_work_now_leaves(rig):
    assert _standing(rig, rig.say("/produce 9")) == [] and "while the bot is running" in _navigator(rig)[1]


def test_a_busy_bot_leaves_no_command(rig):
    number = rig.fake.next_id = rig.fake.next_id + 1
    message = {"message_id": number, "text": "/jobs", "chat": {"id": 100}, "from": {"id": 7}}
    rig.bot._busy(None, (rig.bot.bot_token.split(":")[0], 1), message)
    assert _standing(rig, number) == [] and "Send it again in a moment" in _navigator(rig)[1]


@pytest.mark.parametrize("typed", [
    "/requeu 27", "/isue the label on the map covers the pin", "/photos 999", "/covers 999", "/photos nowhere upload",
    "/footage 999 | source: https://example.org/01_commons.jpg | licence: CC BY 4.0", "/queue bump 999", "/produce 9",
    "/ask what is wrong with run 999?", "/photos subject 999 Labyrinth of Hawara", "/render 999", "/queue requeue 999"])
def test_a_command_that_was_not_done_leaves_and_is_given_back(rig, typed):
    number = rig.say(typed)
    assert _standing(rig, number) == [] == rig.bot.words_left() and _back(rig, typed), _said(rig)


@pytest.mark.parametrize("typed", ["/queue", "/photos 1", "/status", "/help", "/reviews", "/pause", "/progress",
                                   "/issue The label covers the pin", "/add The Lost Labyrinth", "/ask", "/jobs"])
def test_a_command_that_was_done_leaves_and_nothing_is_given_back(rig, typed):
    assert _standing(rig, rig.say(typed)) == [] and "You sent:" not in _said(rig)


@pytest.mark.parametrize("typed", ["/add The Lost Labyrinth of Egypt", "/issue The label <b> covers & hides the pin",
                                   "/photos subject 1 Labyrinth of Hawara", "/ask why is the pin hidden?"])
def test_a_job_that_fails_gives_its_command_back(rig, typed):
    rig.broken = True
    assert _standing(rig, rig.say(typed)) == [] and _back(rig, typed)


def test_a_handler_that_breaks_the_bot_still_gives_the_command_back(rig, monkeypatch):
    monkeypatch.setattr(rig.bot, "_reference_refusal", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        rig.say("/photos 1")
    assert _back(rig, "/photos 1")


def test_plain_words_stay_and_answers_to_a_question_do_as_before(rig):
    words = rig.say("the map label covers the pin, and I typed a lot about it")
    rig.say("/queue")
    _tap(rig, "qrefresh:")
    assert _standing(rig, words) == [words] == rig.bot.words_left() and "You sent:" not in _said(rig)
    rig.say("/issue")
    rig.broken = True
    answer = rig.say("the third scene has no sound")           # the answer to "/issue": it is no command
    assert _standing(rig, words, answer) == [words, answer]
    rig.broken = False
    rig.say("/clear")
    assert rig.bot.words_left() == []


def test_a_text_as_long_as_telegram_takes_is_given_back_whole(rig):
    rig.broken = True
    typed = "/issue " + " ".join(f"word{n}" for n in range(480))
    assert _standing(rig, rig.say(typed)) == []
    shown = []
    for _page in range(3):
        text = _navigator(rig)[1]
        shown += re.findall(r"word\d+", text)
        assert text.count("<code>") == text.count("</code>") == 1
        turn = next((c for t, c in _buttons(rig).items() if str(c).startswith("page:") and ("▶" in t or "Next" in t)),
                    None)
        if not turn or len(shown) >= 480:
            break
        _tap(rig, turn)
    assert shown == [f"word{n}" for n in range(480)]


def test_a_command_of_another_bot_is_left_alone(rig, monkeypatch):
    monkeypatch.setattr(rig.bot, "_for_another_bot", lambda name: name == "someone_bot")
    assert _standing(rig, number := rig.say("/pause@someone_bot")) == [number]


def test_a_picture_with_a_refused_caption_stays_until_it_was_taken(rig, monkeypatch):
    """It is the operator's own picture, not a text command: it stays, and the answer says what was wrong."""
    monkeypatch.setattr(rig.bot, "download_image", lambda item: b"jpeg")
    typed = "/photos nowhere | source: https://example.org/a | licence: CC0"
    photo = {"photo": [{"file_id": "p"}]}
    refused = rig.say("", **photo, caption=typed)
    assert "Image upload failed" in _said(rig) and _back(rig, typed)
    unknown = rig.say("", **photo, caption="/foto of the dome")
    assert _back(rig, "/foto of the dome")
    clip = rig.say("", video={"file_id": "v", "file_size": 10}, caption="/clip of the dome")
    assert _back(rig, "/clip of the dome")
    album = [rig.say("", **photo, caption=typed, media_group_id="g"), rig.say("", **photo, media_group_id="g")]
    late = rig.say("", **photo, caption=typed, date=int(time.time()) - 90000)
    kept = [refused, unknown, clip, album[0], late]
    assert _standing(rig, *kept, album[1]) == kept == rig.bot.words_left()   # the album's bare picture: as before
    monkeypatch.setattr(telegram_images, "add_image", lambda *a: "topic-1")
    whole = typed.replace("| licence", "| author: A | licence_url: https://x.org/l | licence")
    taken = rig.say("", **photo, caption=whole)
    assert _standing(rig, taken) == [] and _standing(rig, *kept) == kept


def test_a_deletion_that_did_not_get_through_is_asked_again(rig, monkeypatch):
    rig.fake.messages[901] = {"text": "/queue"}
    rig.fake.says["deleteMessage"] = ["down", "down"]
    waits = []
    monkeypatch.setattr("src.telegram_bot.time.sleep", waits.append)
    rig.bot._delete_patiently(901)
    assert 901 in rig.fake.deleted and 2.0 in waits
    rig.fake.messages[902] = {"text": "/queue"}
    rig.fake.says["deleteMessage"] = (400, "Bad Request: message can't be deleted for everyone")
    asked = len(rig.fake.calls)
    rig.bot._delete_patiently(902)
    assert len(rig.fake.calls) == asked + 1                    # refused: not again


def test_a_command_leaves_when_its_job_begins_and_a_restart_gives_it_back(rig, monkeypatch):
    class Never:
        _max_workers = 2

        def submit(self, *a, **k):
            return None
    monkeypatch.setattr(rig.bot, "_background", lambda: Never())
    typed = ["/photos subject 1 Labyrinth of Hawara", "/photos 1 fetch", "/add The Lost Labyrinth of Egypt"]
    assert _standing(rig, *[rig.say(t) for t in typed]) == []  # while they run
    assert rig.bot.jobs.cut_off() == []                        # they are this process's
    later = Jobs(rig.db)                                       # the next process
    monkeypatch.setattr("src.operator_jobs.owner_state", lambda job, now=None: "gone")
    assert later.cut_off() == typed and later.cut_off() == []  # each once
    rig.bot._say_not_done(*typed)
    assert all(_back(rig, t) for t in typed)


def test_the_first_start_takes_the_commands_whose_text_is_known(rig, monkeypatch):
    for mid in (901, 902, 903, 904, 905):
        rig.fake.messages[mid] = {"text": "x"}
    rig.db.set_setting("command-refused", json.dumps({"903": "photosubject 1 Labyrinth of Hawara"}))
    rig.db.set_setting("commands-asked", json.dumps({"904": "/add The Lost Labyrinth", "905": "/accounts"}))
    rig.db.set_setting(rig.bot.WORDS, "[901, 902]")            # only numbers: they may be the operator's own words
    rig.bot._clear_commands_of_before()
    assert _standing(rig, 901, 902, 903, 904, 905) == [901, 902] == rig.bot.words_left()
    assert _back(rig, "/photos subject 1 Labyrinth of Hawara") and _back(rig, "/add The Lost Labyrinth")
    assert "/accounts" not in _said(rig) and "forwardMessage" not in [m for m, _ in rig.fake.calls]
    calls = len(rig.fake.calls)
    rig.bot._clear_commands_of_before()
    assert len(rig.fake.calls) == calls                        # once


@pytest.mark.parametrize("typed", ["/issue The label covers the pin in scene three", "/requeu 27 long words",
                                   "/photos 999", "/queue bump 999", "/photos nowhere upload"])
def test_an_answer_telegram_took_in_no_way_is_on_the_card(rig, monkeypatch, typed):
    real = rig.bot._api

    def api(method, *a, **k):
        if method.startswith(("editMessage", "send")) and method != "sendChatAction":
            raise RuntimeError(f"Telegram {method} failed: HTTP 400 Bad Request: can't parse")
        return real(method, *a, **k)
    monkeypatch.setattr(rig.bot, "_api", api)
    rig.broken = typed.startswith("/issue")
    number = rig.say(typed)
    card = " ".join(i["body"] for i in notes.open_items(rig.db))
    assert _standing(rig, number) == [] and f"<code>{typed}</code>" in html.unescape(card)


def test_the_answer_comes_before_the_message_goes(rig, monkeypatch):
    order = []
    shown, gone = rig.bot.show_dashboard, rig.bot._delete_soon
    monkeypatch.setattr(rig.bot, "show_dashboard", lambda *a, **k: order.append("answer") or shown(*a, **k))
    monkeypatch.setattr(rig.bot, "_delete_soon", lambda mid: order.append(mid) or gone(mid))
    number = rig.say("/requeu 27")
    assert order.index("answer") < order.index(number)


def test_an_edit_that_was_not_taken_never_reads_as_done(rig):
    from src import control
    for said in ("Titles are at most 60 characters (this one is 72).", "Nothing to change.", "✅ Title updated."):
        handler = control.make_command_handler(rig.db, lambda: None, lambda *a, **k: "",
                                               run_actions={"edit": lambda run, changes, said=said, **k: said})
        reply = handler("edittext", f"{rig.key} title: {'x' * 72}")
        assert reply == said and rig.bot._refuses("edittext", "x", reply) != said.startswith("✅")


def test_what_was_sent_while_the_bot_was_off_is_named_each_and_no_title_is_lost(rig):
    long_ago = int(time.time()) - 90000
    typed = ["/add The Lost Labyrinth of Egypt", "/add The Singing Stones of Sardinia", "/photos subject 1 Hawara",
             "/isue the pin hides", "some own words here", "/review 1 2", "/queue"]
    numbers = [rig.say(t, date=long_ago) for t in typed]
    assert _standing(rig, *numbers) == [numbers[4]] == rig.bot.words_left()
    assert all(_back(rig, t) for t in typed) and "7 messages" in _navigator(rig)[1]
    rig.bot._say_not_done("/later")                            # a restart after it: those before are still named
    assert all(_back(rig, t) for t in [*typed, "/later"])
    body = notes.open_item(rig.db, rig.bot.NOT_DONE_KEY)["body"]
    assert notes._item_body(body, open_lines=6)[0].count("<code>") == 8   # on its page each is one tap to copy


def test_two_titles_that_both_failed_are_both_given_back(rig, monkeypatch):
    waiting = []

    class Later:
        _max_workers = 2

        def submit(self, run, *a):
            waiting.append(run)
    monkeypatch.setattr(rig.bot, "_background", lambda: Later())
    rig.broken = True
    numbers = [rig.say("/add The Lost Labyrinth of Egypt"), rig.say("/add The Singing Stones of Sardinia")]
    for run in waiting:
        run()
    assert _standing(rig, *numbers) == []
    assert _back(rig, "/add The Lost Labyrinth of Egypt") and _back(rig, "/add The Singing Stones of Sardinia")
