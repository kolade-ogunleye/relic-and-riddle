"""rc100: a typed /render with a topic's ID or words makes that topic or says why not, and every answer names the topic
that starts (a run asked for one topic went through the queue and made another)."""
import pytest

import main
from src import control
from src.control import make_command_handler
from tests.test_tg_g6_2026_12_05 import _render_handler, _say, _shown, _wired_bot


@pytest.fixture
def world(db):
    started = []
    with db._conn() as conn:
        conn.execute("UPDATE topics SET title='The Missing Nose' WHERE id='03_topic'")
    return db, started, _render_handler(db, started)


def _text(reply):
    return reply[0] if isinstance(reply, tuple) else reply


@pytest.mark.parametrize("words", ["03_topic", "#03_topic", "3", "03_TOPIC", "03-topic", "The Missing Nose",
                                   "missing nose"])
def test_the_topic_the_words_name_is_made_and_named(world, words):
    db, started, handler = world
    assert "Run: The Missing Nose" in _text(handler("render", words))
    assert started == [["--topic-id", "03_topic"]]


@pytest.mark.parametrize("words", ["03_topic fresh script", "fresh script 03_topic", "missing fresh script nose"])
def test_options_may_stand_anywhere(world, words):
    _, started, handler = world
    assert "The Missing Nose" in _text(handler("render", words))
    assert started == [["--topic-id", "03_topic", "--fresh-from", "script"]]


@pytest.mark.parametrize("words, why", [("sphinx", "there is no such topic"), ("topic", "topics have these words"),
                                        ("99", "there is no such topic"),
                                        ("nose", "did you mean “The Missing Nose”? Then send /render 3"),
                                        ("the nose now", "there is no such topic"),
                                        ("the nose", "did you mean “The Missing Nose”?"),
                                        ("fresh paint", "Use /render fresh STEP"),
                                        ("sphinx fresh script", "there is no such topic")])
def test_words_that_name_no_one_topic_start_nothing_and_say_why(world, words, why):
    _, started, handler = world
    assert why in _text(handler("render", words)) and started == []


def test_a_topic_that_is_not_queued_starts_nothing_else(world):
    db, started, handler = world
    db.record_topic_status("03_topic", "published")
    reply = _text(handler("render", "03_topic"))
    assert "03_topic can't be rendered: it is published" in reply and started == []


def test_through_the_bot(world, monkeypatch):
    db, started, handler = world
    bot, wire = _wired_bot(db, monkeypatch)
    _say(bot, handler, "/render 03_topic")
    assert started == [["--topic-id", "03_topic"]] and "Run: The Missing Nose" in _shown(wire)


def test_a_bare_render_makes_the_topic_the_button_offers_and_names_it(world, monkeypatch):
    db, started, handler = world
    monkeypatch.setattr(control, "render_offer", lambda *a: (db.get_topic_by_id("03_topic"), False))
    assert "Run: The Missing Nose" in _text(handler("render", ""))
    assert started == [["--topic-id", "03_topic", "--offered"]]
    assert main.render_options_words(started[0]) == ""


def test_a_run_already_going_is_not_announced_as_one_that_starts(db):
    from src.notifications import Outcome
    busy = Outcome("A run is already in progress.", done=False)
    handler = make_command_handler(db, lambda: None, lambda *a, **k: busy)
    reply = _text(handler("render", "03_topic"))
    assert reply.startswith("A run is already in progress.") and "Run:" not in reply


@pytest.mark.parametrize("words", ["3 reuse run_03_topic_1", "3 reuse 7", "reuse run_03_topic_1 3"])
def test_reuse_takes_a_run_by_its_name_or_number(world, words):
    db, started, handler = world
    db.create_run("run_03_topic_1", "03_topic")
    reply = _text(handler("render", words))
    if "7" in words:
        assert "There is no run 7" in reply and started == []
    else:
        assert "Run: The Missing Nose" in reply
        assert started == [["--topic-id", "03_topic", "--reuse-from", "run_03_topic_1"]]


def test_with_no_topic_ready_a_bare_render_says_how_the_topic_is_chosen(world, monkeypatch):
    db, started, handler = world
    monkeypatch.setattr(control, "render_offer", lambda *a: (None, False))
    first = db.get_next_topic()["title"]
    reply = _text(handler("render", ""))
    assert started == [None] and first in reply and "progress card names the topic" in reply


def test_reused_work_names_its_topic(world):
    db, started, handler = world
    db.create_run("run_03_topic_1", "03_topic")
    reply = _text(handler("render", "reuse run_03_topic_1"))
    assert "The Missing Nose" in reply and started == [["--reuse-from", "run_03_topic_1"]]


@pytest.mark.parametrize("named, offered", [(True, False), (True, True), (False, False)])
def test_only_a_topic_you_named_never_becomes_another(db, tmp_path, monkeypatch, named, offered):
    from src.fact_sheet import FactStarvedTopicError
    from tests.test_tg_g9_notices import _coordinator_with_backups, _rows
    coord = _coordinator_with_backups(db, tmp_path, monkeypatch)
    made = []

    def starve(topic, *a, **k):
        made.append(topic["id"])
        raise FactStarvedTopicError("only 2 verified facts")
    monkeypatch.setattr(coord, "_produce_and_publish", starve)
    monkeypatch.setattr(coord, "_named_topic_not_ready", lambda topic: None)
    coord.run_cycle("01_topic", auto_approve=False, dry_run=False, run_id="run_01_topic_s", named=named,
                    **({"offered": True} if offered else {}))
    asked = named and not offered
    assert (made == ["01_topic"]) == asked
    assert any("You asked for this topic" in r["body"] for r in _rows(db, "fact-starved")) == asked
