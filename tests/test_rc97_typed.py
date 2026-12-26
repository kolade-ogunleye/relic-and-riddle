"""rc97 (phone, 26 December 2026): seven "/photos <topic> fetch" stood in the chat for hours, each refused because
Commons' search was too busy. A text of the operator's own stays when the bot could not use it; a command does not stand
for what typing it again cannot mend, and a refused one stands only until the next."""
import json
import time

import pytest

from src import notifications as notes
from src import telegram_images
from src.operator_jobs import NotNow, final_refusal, refusal_of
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


def test_a_mistyped_command_stands_until_the_next_one(rig):
    first = rig.say("/requeu 27")
    second = rig.say("/photos 999")
    third = rig.say("/covers 999")
    assert _standing(rig, first, second, third) == [third] == rig.bot.words_left()   # never more than one
    rig.bot.layout.repost.sweep(force=True, below=rig.fake.next_id + 1, depth=200)
    assert _standing(rig, third) == [third]
    rig.say("/queue")
    assert _standing(rig, third) == [] and rig.bot.words_left() == []


def test_a_mistyped_command_stands_until_the_next_tap(rig):
    number = rig.say("/photos 999")
    _tap(rig, "qrefresh:")
    assert _standing(rig, number) == [] and rig.bot.words_left() == []


def test_the_operators_own_words_stay_through_all_of_it(rig):
    words = [rig.say("the map label covers the pin, and I typed a lot about it"),
             rig.say("/footage 999 | source: https://example.org/a | licence: CC BY 4.0"),
             rig.say("/ask what is wrong with run 999?"),
             rig.say("/isue the label on the map covers the pin")]
    rig.broken = True
    words.append(rig.say("/issue The label on the map covers the pin in the third scene"))
    rig.broken = False
    refused = rig.say("/photos 999")
    rig.say("/queue")
    _tap(rig, "qrefresh:")
    assert _standing(rig, *words, refused) == words == rig.bot.words_left()


def test_a_title_is_not_lost_with_a_failure(rig):
    rig.broken = True
    number = rig.say("/add The Lost Labyrinth of Egypt")
    assert _standing(rig, number) == [number]
    rig.broken = False
    rig.say("/queue")
    assert _standing(rig, number) == []


def test_a_command_whose_job_a_restart_cut_off_leaves_at_the_next_start(rig):
    rig.db.set_setting(rig.bot.ASKED, json.dumps({
        "901": "/photos 1 fetch", "903": "/add The Lost Labyrinth of Egypt",
        "904": "/photos subject 1 Labyrinth of Hawara"}))
    rig.db.set_setting(rig.bot.WORDS, "[902]")                 # from before the upgrade: nobody can say what it is
    assert set(rig.bot.words_left()) == {901, 902, 903, 904}
    rig.bot._drop_unfinished_commands()
    assert rig.bot.words_left() == [902, 903, 904]             # a title typed is not lost
    body = notes.open_item(rig.db, "typed-while-off")["body"]
    assert "/photos 1 fetch" in body and "Lost Labyrinth" in body and "Labyrinth of Hawara" in body


def test_a_job_that_runs_is_known_by_what_was_typed(rig, monkeypatch):
    class Never:
        _max_workers = 2

        def submit(self, *a, **k):
            return None
    monkeypatch.setattr(rig.bot, "_background", lambda: Never())
    numbers = [rig.say("/photos subject 1 Labyrinth of Hawara"), rig.say("/photos 1 fetch")]
    assert _standing(rig, *numbers) == numbers                 # while they run
    rig.bot._drop_unfinished_commands()                        # the next process
    assert _standing(rig, *numbers) == numbers[:1] == rig.bot.words_left()


def test_what_was_sent_while_the_bot_was_off_is_named_each_and_no_title_is_lost(rig):
    long_ago = int(time.time()) - 90000
    typed = ["/add The Lost Labyrinth of Egypt", "/add The Singing Stones of Sardinia", "/photos subject 1 Hawara",
             "/isue the pin hides", "some own words here", "/photos 1 fetch", "/queue"]
    numbers = [rig.say(t, date=long_ago) for t in typed]
    assert _standing(rig, *numbers) == [*numbers[:5], numbers[6]]   # of the plain commands the last one
    body = notes.open_item(rig.db, "typed-while-off")["body"]
    assert all(t in body for t in typed) and "7 messages" in _navigator(rig)[1]


def test_two_titles_that_both_failed_both_stay_and_are_named(rig, monkeypatch):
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
    assert _standing(rig, *numbers) == numbers
    said = _navigator(rig)[1] + " ".join(i["title"] + i["body"] for i in notes.open_items(rig.db))
    assert "Lost Labyrinth of Egypt" in said and "Singing Stones of Sardinia" in said
    rig.broken = False
    rig.say("/queue")
    assert _standing(rig, *numbers) == numbers[:1]             # the last one was seen; the first may not have been


@pytest.mark.parametrize("typed", ["/isue pin hides label", "/ad The Great Mosque"])
def test_an_unknown_command_with_words_after_it_is_your_text(rig, typed):
    number = rig.say(typed)
    rig.say("/queue")
    assert _standing(rig, number) == [number]


def test_a_job_that_ends_later_never_takes_the_words_of_the_message_being_read(rig):
    words = rig.say("the map label covers the pin, and I typed a lot about it")
    rig.bot._settle_command(words - 1, "photos", "1 fetch", "passing")
    assert rig.bot._typed_kept == words and rig.bot.words_left() == [words]
    rig.bot._settle_command(words, "photos", "1 fetch", "passing")
    assert _standing(rig, words) == [words]


@pytest.mark.parametrize(("said", "outcome"), [
    ("⚠️ Already running: Petra is being made.", "passing"), ("⚠️ The bot is busy. Nothing was done.", "passing"),
    ("Topic 4 can't be rendered: its review waits, held until later.", "refused"),
    ("There is no topic 999.", "refused"), ("📋 Queue · 3 ready", "done")])
def test_what_an_answer_in_words_means(rig, said, outcome):
    assert rig.bot._outcome_of("render", "4", said) == outcome


def test_clear_takes_the_refused_command_too(rig):
    rig.say("/photos 999")
    rig.say("/clear")
    assert rig.bot.words_left() == []
