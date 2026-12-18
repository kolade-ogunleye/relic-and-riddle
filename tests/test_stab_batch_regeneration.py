"""Stability release, 18 Dec 2026 (production): `/produce 4` stalled when its episode's new version failed.

The operator pressed Regenerate on the batch's episode (run A); the new version (run B) failed (MissingAssetsError,
photo coverage). The worker's failure result names no run, and a launcher only looked for the run a worker made
when the worker was the batch's own launch, so the failure never reached the batch: produce_remaining stayed at 3,
nothing started, and `/produce 3` was refused ("Nothing new was started") by the batch nothing would ever move."""
import json
from datetime import UTC, datetime

import pytest

import main
from test_b1209_l3_batch_slot import _batch, _bot, _end, _queue, _run, _topics, _waits
from test_rc_regenqueue import _daemon, _join_review_waits

MISSING = "MissingAssetsError: photo coverage 3 of 6 sites"


def _episode_regenerated(db):
    """A /produce 4 whose first episode (run_a) the operator asked a new version of."""
    t1 = _topics(db)[0]
    _batch(db, 3)
    _run(db, "run_a", t1)
    main.note_batch_episode(db, "run_a")
    db.update_run("run_a", "regenerate")
    return t1


def _regeneration(t1):
    return ["--topic-id", t1, "--regenerate-from", "run_a"]


def _record(db):
    return json.loads(db.get_setting(main.BATCH_EPISODE_KEY))


# ------------------------------------------------------------------------------- (a) the new version fails
@pytest.mark.parametrize("made", [True, False], ids=["run_made", "failed_before_its_run"])
def test_a_daemon_a_failed_new_version_moves_the_batch_on_once(db, monkeypatch, made):
    t1 = _episode_regenerated(db)

    def during(captured):
        if made:
            _run(db, "run_b", t1, "failed", error=MISSING)
        return {"status": "failed", "error": MISSING}                   # a failed worker's result names no run
    d = _daemon(db, monkeypatch, during, t1)
    d.jobs.clear()
    d.run(manual=True, extra=_regeneration(t1))                         # the Regenerate's run, not a batch launch
    failed = [s for s in d.said if "Batch episode failed" in s]
    assert len(failed) == 1 and "photo coverage 3 of 6 sites" in failed[0] and "MissingAssetsError" not in failed[0]
    (job,) = d.started()                                                # the next topic, once
    assert job["batch"] is True and db.get_setting("produce_remaining") == "2"
    assert _record(db)["done"] is True
    d.run(manual=True, extra=_regeneration(t1))                         # anything later about it: counted once
    assert db.get_setting("produce_remaining") == "2" and [e.get("batch") for e in _queue(db)] == [True]
    assert len([s for s in d.said if "Batch episode failed" in s]) == 1


def test_a_bot_a_failed_new_version_moves_the_batch_on_once(db, monkeypatch):
    t1 = _episode_regenerated(db)
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "regenerate", "topic_id": t1, "status": "regenerate"})
    bot.follow("run_a", resend=False)                                   # the review's Regenerate
    _waits(bot)[-1].target()
    assert len(bot.launched) == 1 and "--regenerate-from" in bot.launched[0]
    assert db.get_setting("produce_remaining") == "3"                   # it waits for the new version
    _run(db, "run_b", t1, "failed", error=MISSING)
    _end(bot, bot.procs[0], {"status": "failed", "error": MISSING}, rc=1)
    assert [s for s in bot.said if "Batch episode failed" in s and "photo coverage" in s]
    assert len(bot.launched) == 2 and "--regenerate-from" not in bot.launched[1]   # the next topic, at once
    assert db.get_setting("produce_remaining") == "2"


def test_a_the_same_failure_limit_counts_a_failed_new_version(db):
    t1, t2, t3 = _topics(db)
    _batch(db, 6)
    said = []
    for i, topic in enumerate((t1, t2)):
        _run(db, f"run_{i}", topic, "failed", error=MISSING)
        assert main.batch_step(db, "failed", lambda text, **k: said.append(text), run_id=f"run_{i}", launched=True)
    _run(db, "run_e", t3)
    main.note_batch_episode(db, "run_e")
    _run(db, "run_e2", t3, "failed", error=MISSING)                     # its new version, the third in a row
    assert main.batch_step(db, "failed", lambda text, **k: said.append(text), run_id="run_e2") is False
    assert "the same failure 3 times in a row" in said[-1] and db.get_setting("produce_remaining") == "0"


# ------------------------------------------------------------------------------- (b) the new version is reviewed
def test_b_a_new_version_that_reaches_review_keeps_the_batch_waiting(db, monkeypatch):
    t1 = _episode_regenerated(db)

    def during(captured):
        _run(db, "run_b", t1)
        return {"status": "pending_approval", "handed_off": True, "run_id": "run_b"}
    d = _daemon(db, monkeypatch, during, t1, approval=lambda run_id, **k: {"decision": "pending"})
    d.jobs.clear()
    d.run(manual=True, extra=_regeneration(t1))
    _join_review_waits()
    assert db.get_setting("produce_remaining") == "3" and d.started() == []
    assert not any("Batch" in s for s in d.said)
    assert _record(db)["run_id"] == "run_b" and _record(db)["done"] is False   # its decision moves the batch


# ------------------------------------------------------------------------------- (c) /produce and a stale batch
def _stale(db):
    """Production's settings on 18 Dec: 3 left, the episode record not done, its new version failed."""
    t1 = _episode_regenerated(db)
    _run(db, "run_b", t1, "failed", error=MISSING)


def _produce(db, n=3):
    launched = []
    reply = main.reserve_batch(db, n, lambda: launched.append(1) or "started", lambda: None)
    return str(reply), launched


def test_c_a_batch_with_no_live_episode_is_replaced_by_produce(db):
    _stale(db)
    reply, launched = _produce(db)
    assert "Producing 3 episode(s)" in reply and "replaces" in reply and launched == [1]
    assert db.get_setting("produce_remaining") == "2"
    assert datetime.fromisoformat(db.get_setting(main.BATCH_STARTED_KEY)) <= datetime.now(UTC)
    assert not main.batch_owns(db, "run_b")                             # the old episode no longer moves it


@pytest.mark.parametrize("live", ["review_open", "new_version_queued", "next_episode_queued", "regeneration_asked",
                                  "no_record_yet", "stepped"])
def test_c_a_batch_with_a_live_episode_still_refuses_produce(db, live):
    t1 = _episode_regenerated(db)
    if live == "review_open":
        _run(db, "run_b", t1)                                           # the new version is under review
    elif live == "new_version_queued":
        _run(db, "run_b", t1, "failed", error=MISSING)
        _run(db, "run_c", t1, "rejected")
        main.queue_manual_run(db, {"content_format": "reel", "extra": ["--regenerate-from", "run_c", "--topic-id", t1]})
    elif live == "next_episode_queued":
        _run(db, "run_b", t1, "failed", error=MISSING)
        main.queue_manual_run(db, {"content_format": "reel", "batch": True})
    elif live == "no_record_yet":
        db.set_setting(main.BATCH_EPISODE_KEY, "")                      # the first episode is still being made
    elif live == "stepped":
        db.set_setting(main.BATCH_EPISODE_KEY, json.dumps({**_record(db), "done": True}))
    # "regeneration_asked": run_a is "regenerate" and its new version has not been made yet
    reply, launched = _produce(db)
    assert "Nothing new was started" in reply and launched == [] and db.get_setting("produce_remaining") == "3"
