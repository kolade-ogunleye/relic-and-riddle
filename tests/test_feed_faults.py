"""src/feed_faults.py, tested directly (audit of rc103: no test named it). A source the daily Facebook posts could not
read is left out of the pass and said once: again only when its reason changes or after AGAIN days."""
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from src import feed_faults, notifications

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)


class Settings:
    """The two calls of the database that the module makes."""

    def __init__(self, held=None):
        self.held = {} if held is None else {feed_faults.SAID: held}

    def get_setting(self, key):
        return self.held.get(key)

    def set_setting(self, key, value):
        self.held[key] = value

    def said(self):
        return json.loads(self.held.get(feed_faults.SAID) or "{}")


@pytest.fixture
def told(monkeypatch):
    feed_faults._found.clear()
    out = []
    monkeypatch.setattr(notifications, "say", lambda send, text, **kw: out.append((text, kw)))
    yield out
    feed_faults._found.clear()


def send(*a, **kw):
    raise AssertionError("the notice goes through notifications.say")


def test_a_fault_is_logged_with_its_traceback_and_said_once(told, caplog):
    db = Settings()
    with caplog.at_level(logging.WARNING, logger="src.feed_faults"):
        feed_faults.note("the plan of the week", ValueError("no JSON"))
    assert "the plan of the week could not be used" in caplog.text and caplog.records[0].exc_info
    feed_faults.tell(db, send, NOW)
    (text, kw), = told
    assert "a source could not be read" in text and "• the plan of the week: ValueError: no JSON" in text
    assert "It is left out; the posts are written from the others." in text
    assert kw == {"section": "info", "key": "fbweek-fault", "replace": True}
    assert db.said() == {"the plan of the week": {"why": "ValueError: no JSON", "at": NOW.isoformat()}}
    assert feed_faults._found == {}               # the next pass starts empty


def test_the_same_fault_is_not_said_again_until_again_days_have_passed(told):
    db = Settings()
    for day in (0, 1, 29):
        feed_faults.note("a fact sheet", KeyError("facts"))
        feed_faults.tell(db, send, NOW + timedelta(days=day))
    assert len(told) == 1
    feed_faults.note("a fact sheet", KeyError("facts"))
    feed_faults.tell(db, send, NOW + feed_faults.AGAIN + timedelta(days=1))
    assert len(told) == 2
    assert db.said()["a fact sheet"]["at"] == (NOW + feed_faults.AGAIN + timedelta(days=1)).isoformat()


def test_a_changed_reason_is_said_at_once_and_only_the_new_ones_are_listed(told):
    db = Settings()
    feed_faults.note("a fact sheet", KeyError("facts"))
    feed_faults.note("the calendar", ValueError("no date"))
    feed_faults.tell(db, send, NOW)
    feed_faults.note("a fact sheet", OSError("gone"))
    feed_faults.note("the calendar", ValueError("no date"))
    feed_faults.tell(db, send, NOW + timedelta(days=1))
    assert len(told) == 2
    assert "a fact sheet: OSError: gone" in told[1][0] and "the calendar" not in told[1][0]
    assert db.said()["the calendar"]["at"] == NOW.isoformat()          # the one not said again keeps its day


def test_the_first_fault_of_a_source_stands_for_the_pass(told):
    feed_faults.note("a fact sheet", KeyError("first"))
    feed_faults.note("a fact sheet", KeyError("second"))
    assert feed_faults._found == {"a fact sheet": "KeyError: 'first'"}


def test_an_error_that_names_its_own_source_is_filed_under_it(told):
    error = ValueError("unreadable")
    error.source = "the episode's record"
    feed_faults.note("another topic for a day", error)
    assert list(feed_faults._found) == ["the episode's record"]


def test_a_long_reason_is_cut_and_markup_in_it_is_escaped(told):
    db = Settings()
    feed_faults.note("row <7> & co", ValueError("<b>" + "x" * 500))
    assert len(feed_faults._found["row <7> & co"]) == 200
    feed_faults.tell(db, send, NOW)
    text = told[0][0]
    assert "• row &lt;7&gt; &amp; co: ValueError: &lt;b&gt;xxx" in text and "<b>xxx" not in text


def test_nothing_found_says_nothing_and_stores_nothing(told):
    db = Settings()
    feed_faults.tell(db, send, NOW)
    assert told == [] and db.held == {}


def test_without_a_way_to_say_it_nothing_is_stored_as_said(told):
    db = Settings()
    feed_faults.note("a fact sheet", KeyError("facts"))
    feed_faults.tell(db, None, NOW)
    assert told == [] and db.held == {} and feed_faults._found == {}
    feed_faults.note("a fact sheet", KeyError("facts"))
    feed_faults.tell(db, send, NOW)
    assert len(told) == 1                          # so it is said the first time it can be


@pytest.mark.parametrize("held", ["not json", "[1, 2]", '"a string"', "null"])
def test_a_record_of_what_was_said_that_cannot_be_read_counts_as_empty(told, held):
    db = Settings(held)
    feed_faults.note("a fact sheet", KeyError("facts"))
    feed_faults.tell(db, send, NOW)
    assert len(told) == 1 and list(db.said()) == ["a fact sheet"]
