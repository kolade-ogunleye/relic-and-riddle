"""rc86 bot fixes 1, fix round 1, R8: no exception leaves `_process_update` from the check made before a job.

A9 asks the handler, before a job is started, whether it would refuse the topic or set a command names. The check
itself can raise (a real raise: "Ambiguous topic ID" from numbered_topic): typed, the message was deleted and nothing
was answered; tapped, "Working" and nothing else (review experiment S2). Now a refusal the check raises is the answer
(1 screen in plain words, no job), and any other failure of the check lets the command go ahead as it did before the
check existed."""
import sqlite3
import time

import pytest

from tests.test_rc86_a19_authorise_first import _rig


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _handler(seen, check):
    def handler(action, args):
        seen.append((action, args))
        return f"<b>{action}</b>"
    handler.reference_refusal = check
    return handler


def _ambiguous(command, args):
    raise ValueError("Ambiguous topic ID")


def _typed(mid=7700, text="/photos fetch t:dup"):
    return {"update_id": 77, "message": {"message_id": mid, "chat": {"id": 100}, "from": {"id": 7, "username": "op"},
                                         "date": int(time.time()), "text": text}}


def _tapped(dash, data="fetchimages:t:dup"):
    return {"update_id": 78, "callback_query": {"id": "q", "from": {"id": 7}, "data": data, "message": {
        "message_id": dash, "chat": {"id": 100}, "date": int(time.time()), "text": "x"}}}


def _said(make_update, check, db, monkeypatch):
    """What one update did with `check` as the handler's pre-check: (commands run, tap answers, screens drawn)."""
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    seen, since = [], len(fake.calls)
    bot._process_update(make_update(dash), _handler(seen, check))     # the tip: ValueError left _process_update
    bot.drain()
    return seen, answers, [d.get("text", "") for m, d in fake.calls[since:] if m != "deleteMessage"], fake, dash


def test_a_refusal_raised_by_the_check_is_the_one_answer_to_a_typed_command(db, monkeypatch):
    seen, answers, screens, fake, dash = _said(lambda dash: _typed(), _ambiguous, db, monkeypatch)
    assert seen == []                                                 # no job, nothing run
    # rc92: it says that nothing was done; rc97: and gives the command back, which left the chat
    said = "🤔 Ambiguous topic ID\nNothing was done.\nYou sent: <code>/photos fetch t:dup</code>"
    assert screens.count(said) == 1 and screens[-1] == said           # exactly 1 answer, in plain words
    shown = {m: d["text"] for m, d in fake.messages.items() if m not in fake.deleted}
    assert said in shown.values() and 7700 in fake.deleted


def test_a_refusal_raised_by_the_check_is_the_one_answer_to_a_tap(db, monkeypatch):
    seen, answers, screens, fake, dash = _said(_tapped, _ambiguous, db, monkeypatch)
    assert seen == []
    assert answers[-1] == "That is no longer here"                    # the tip: "Working" and nothing else
    said = "🤔 That is no longer here.\nAmbiguous topic ID"
    assert screens.count(said) == 1 and fake.messages[dash]["text"] == said


@pytest.mark.parametrize("make", [lambda dash: _typed(), _tapped], ids=["typed", "tapped"])
def test_a_raised_refusal_reads_exactly_as_a_returned_one(db, monkeypatch, make, tmp_path):
    """The same answers and the same screens, in the same order, as when the check returns its sentence (A9)."""
    from src.db import PipelineDatabase
    raised = _said(make, _ambiguous, db, monkeypatch)[:3]
    other = PipelineDatabase(db_path=tmp_path / "other.db", topic_bank_file=db.topic_bank_file)
    returned = _said(make, lambda command, args: "Ambiguous topic ID", other, monkeypatch)[:3]
    assert raised == returned


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database is locked"), KeyError("run_dir"),
                                   RuntimeError("Telegram getFile failed: https://example.org/secret")])
def test_a_check_that_fails_lets_the_command_go_ahead_and_shows_none_of_its_text(db, monkeypatch, error, caplog):
    """Not a refusal: the check itself failed. The command runs as it did before the check existed (its own job says
    what it finds), nothing is raised, and the check's error is in the log only."""
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)

    def check(command, args):
        raise error
    for update in (_typed(), _tapped(dash)):
        seen = []
        bot._process_update(update, _handler(seen, check))
        bot.drain()
        for _ in range(50):
            if not bot.jobs.active:
                break
            time.sleep(0.1)
        assert seen == [("fetchimages", "t:dup")]
        assert not any(str(error.args[0]) in str(d) for m, d in fake.calls)
    assert sum("The check before /fetchimages did not run" in r.getMessage() for r in caplog.records) == 2
