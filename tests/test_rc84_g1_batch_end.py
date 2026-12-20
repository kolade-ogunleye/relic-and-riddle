"""rc84 Group 1, item 7: a /produce batch that ends by its age clears its counter and says so once, in words that fit.

A batch older than BATCH_MAX_HOURS is never continued (batch_owns refuses its episodes), but nothing cleared its
counter: production kept produce_remaining=3 for days and the Queue said "Batch in progress · 3 more" whenever a run
was being made. The one notice it could give said "Batch stopped … (or before this release)", as if something had just
failed; and it had no key, so a new /produce never answered it."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

import main
from src import control
from src import notifications as notes


def _batch(db, remaining, hours_ago):
    db.set_setting("produce_remaining", str(remaining))
    db.set_setting(main.BATCH_STARTED_KEY, (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat())


def test_an_expired_batch_reads_as_no_batch(db):
    _batch(db, 3, main.BATCH_MAX_HOURS + 1)
    assert control.batch_remaining(db) == 0 and main._batch_remaining(db) == 0
    _batch(db, 3, 1)
    assert control.batch_remaining(db) == 3


def test_the_next_outcome_ends_it_clears_the_counter_and_says_it_once(db):
    """Any outcome after the batch's age (here an unrelated run's) ends it: the counter is 0, one item says so."""
    _batch(db, 3, main.BATCH_MAX_HOURS + 2)
    said = []
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_daily", tid)
    assert main.batch_step(db, "published", lambda text, **k: said.append((text, k)), run_id="run_daily") is False
    assert db.get_setting("produce_remaining") == "0"
    assert len(said) == 1
    text, kw = said[0]
    assert text.startswith("⏹ <b>Batch ended</b>: 3 episodes not started.")
    assert f"A /produce batch runs for {main.BATCH_MAX_HOURS} h, and it began " in text
    assert "before this release" not in text and "stopped" not in text
    assert kw.get("key") == control.BATCH_ENDED_KEY and kw.get("section") == "info"
    main.batch_step(db, "published", lambda text, **k: said.append((text, k)), run_id="run_daily")
    assert len(said) == 1                                  # once


def test_its_own_episode_after_expiry_moves_nothing_and_ends_it(db):
    _batch(db, 2, main.BATCH_MAX_HOURS + 1)
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_ep", tid)
    said = []
    assert main.batch_step(db, "rejected", lambda text, **k: said.append(text), run_id="run_ep", launched=True) is False
    assert db.get_setting("produce_remaining") == "0"
    assert json.loads(db.get_setting(control.MANUAL_QUEUE_KEY) or "[]") == []
    assert len(said) == 1 and "2 episodes not started" in said[0]


def test_the_queue_never_shows_an_expired_batch_in_progress(db, monkeypatch):
    """The Queue screen with a run being made: an expired batch is ended there too (its item filed in the panel)."""
    from src.control import make_command_handler
    assert sum(t.get("status") == "queued" for t in db.list_all_topics()) >= 2
    _batch(db, 3, main.BATCH_MAX_HOURS + 5)
    db.set_setting(control.RUN_STARTING_KEY, json.dumps({"topic": db.list_all_topics()[0]["id"],
                                                         "at": control.clock.time()}))
    h = make_command_handler(db, lambda: None, lambda: "", produce_batch=lambda n: "")
    text, _ = h("qrefresh", "")
    assert "Batch in progress" not in text
    assert db.get_setting("produce_remaining") == "0"
    assert notes.has_open(db, control.BATCH_ENDED_KEY)


def test_a_live_batch_is_untouched(db):
    _batch(db, 3, 1)
    assert control.end_expired_batch(db, lambda *a, **k: pytest.fail("a live batch says nothing")) == 0
    assert db.get_setting("produce_remaining") == "3"


def test_a_new_produce_answers_the_ended_batch_item(db):
    _batch(db, 3, main.BATCH_MAX_HOURS + 1)
    control.end_expired_batch(db)
    assert notes.has_open(db, control.BATCH_ENDED_KEY)
    main.reserve_batch(db, 2, launch=lambda: "started", busy=lambda: None)
    assert not notes.has_open(db, control.BATCH_ENDED_KEY)
    assert db.get_setting("produce_remaining") == "1"
