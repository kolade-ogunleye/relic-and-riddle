"""rc86 bot fixes 1, fix round 1, A9: an operator-written refusal raised as another exception type is shown again.

A9 showed only a ValueError's message and replaced every other exception's with "Something went wrong inside the
bot. Its log has the details." Sentences written for the operator and raised as a RuntimeError were lost with the
rest (src/control.py: "Could not give the report an issue number; send it again." was shown by the release before).
One type, operator_jobs.Refusal, is let through by type; the raise sites that carry an operator sentence raise it
(or a subclass), and a library's or Python's own message is still never shown."""
import json
import sqlite3

import pytest
import requests

from src import operator_jobs
from src.db import QueueEmpty
from src.operator_jobs import NO_NETWORK, NOT_SAID, Refusal, failure_words, refusal_of
from src.telegram_bot import refusal_screen
from tests.test_rc86_a20_typed_wait_ends import _rig

NUMBER = "Could not give the report an issue number; send it again."


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _raised(call):
    try:
        call()
    except BaseException as error:  # noqa: BLE001 - whatever it raises is what is read
        return error
    raise AssertionError("it did not raise")


def _throw(error):
    raise error


def test_a_refusal_is_shown_by_type_and_is_still_a_runtime_error():
    error = _raised(lambda: _throw(Refusal(" Send it again. ")))
    assert refusal_of(error) == "Send it again." and failure_words(error) == "Send it again."
    assert refusal_screen(error)[0] == "🤔 Send it again."
    assert isinstance(error, RuntimeError) and not isinstance(error, ValueError)


@pytest.mark.parametrize("make, shown", [
    (lambda: _throw(RuntimeError(NUMBER)), NOT_SAID),                 # the same words, not raised as a refusal
    (lambda: _throw(PermissionError(13, "Permission denied", "C:\\app\\data\\x.json")), NOT_SAID),
    (lambda: {}["run_dir"], NOT_SAID),
    (lambda: _throw(sqlite3.OperationalError("database is locked")), NOT_SAID),
    (lambda: json.loads("{"), NOT_SAID),
    (lambda: int("x"), NOT_SAID),
    (lambda: _throw(requests.ConnectionError("HTTPSConnectionPool(host='api.telegram.org', port=443)")), NO_NETWORK),
    (lambda: requests.get("no-scheme/path"), NO_NETWORK),
], ids=["RuntimeError", "PermissionError", "KeyError", "sqlite", "json", "int", "ConnectionError", "MissingSchema"])
def test_no_other_type_and_no_library_s_message_is_shown(make, shown):
    error = _raised(make)
    assert refusal_of(error) == "" and failure_words(error) == shown
    assert str(error) not in refusal_screen(error)[0] or not str(error)


def test_the_issue_number_refusal_is_raised_as_a_refusal_and_reaches_the_screen(db, monkeypatch, tmp_path):
    """src/control.py: every candidate number taken. Typed /issue runs as a job; its card says the sentence."""
    from src import config
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues", raising=False)
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    monkeypatch.setattr(db, "record_issue", lambda *a, **k: _throw(sqlite3.IntegrityError("UNIQUE constraint failed")))
    error = _raised(lambda: handler("issue", "the map label covers the pin"))
    assert type(error) is Refusal and str(error) == NUMBER
    say("/issue the map label covers the pin")
    bot.drain()
    text = fake.messages[bot._current_panel(dash)]["text"]            # rc92: the navigator, under what was typed
    assert NUMBER in text and NOT_SAID not in text                    # the tip: "Something went wrong inside the bot"
    assert "UNIQUE" not in text


def test_an_empty_queue_s_sentence_is_a_refusal_and_still_caught_as_before():
    words = "Nothing is queued. Add new topics with /ideas research (or `python main.py topic propose`)."
    error = _raised(lambda: _throw(QueueEmpty(words)))
    assert refusal_of(error) == words                                 # the tip: ""
    assert isinstance(error, RuntimeError) and issubclass(QueueEmpty, Refusal)


def test_no_research_provider_is_said_in_its_own_words(db, monkeypatch):
    from src import gemini, topic_proposer
    monkeypatch.setattr(topic_proposer, "BANK", db.topic_bank_file)   # never the real bank's lock (data/topics)
    monkeypatch.setattr(topic_proposer, "claude_available", lambda: False)
    monkeypatch.setattr(gemini, "available", lambda: False)
    error = _raised(lambda: topic_proposer.propose(db))
    assert isinstance(error, Refusal)
    assert refusal_of(error) == "Neither ANTHROPIC_API_KEY nor GEMINI_API_KEY is configured."


def test_a_failed_job_keeps_a_refusal_s_sentence_and_marks_it_refused(db, monkeypatch, tmp_path):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    bot.start_operator_job("Researching topic ideas", lambda: _throw(Refusal("Gemini is not configured as fallback.")),
                           resource="propose:", navigation=(dash, False, bot._panel_revisions.get(dash, 0)))
    bot.drain()
    with db._conn() as conn:
        [job] = [json.loads(v) for (v,) in conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%'")]
    assert job["state"] == "failed" and job["refused"] is True
    assert operator_jobs.said(job) == "Gemini is not configured as fallback."
    assert "Gemini is not configured as fallback." in fake.messages[dash]["text"]
