"""rc104, item 13: finished videos are made ahead also while reviews are open. No network, no model."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import autopilot, recovery, stock
from src.telegram_bot import INTERRUPTED_ERROR


def test_five_are_kept_ahead_and_a_tap_changes_it(db):
    db.set_setting(autopilot.LIVE, "1")
    assert stock.target(db) == 5 and stock.TARGETS == (0, 3, 5, 8)
    _, rows = autopilot.screen(db)
    taps = [b for row in rows for b in row if b["callback_data"].startswith("v2.selfstock:")]
    assert [b["text"] for b in taps] == ["One a day", "3 ahead", "✅ 5 ahead", "8 ahead"]
    stock.set_target(db, "8")
    assert stock.target(db) == 8
    stock.set_target(db, "7")
    assert stock.target(db) == 8


def test_a_video_starts_by_itself_beside_open_reviews_until_five_are_ahead(db, monkeypatch):
    from src import today
    db.set_setting(autopilot.LIVE, "1")
    now = datetime.now(UTC).replace(hour=18, minute=0)
    monkeypatch.setattr(today, "due_time", lambda db, at: now - timedelta(hours=4))
    monkeypatch.setattr(autopilot.recovery, "tomorrow", lambda n: now + timedelta(hours=9))
    for name, answer in {"made": True, "_disk_short": False, "provider_waits": "", "ready": True, "money": ""}.items():
        monkeypatch.setattr(autopilot, name, lambda *a, _answer=answer, **k: _answer)
    monkeypatch.setattr(stock, "hold", lambda db, run: "")
    topics = [t["id"] for t in db.ranked_topics()] * 5
    for i, t in enumerate(topics[:5]):
        assert autopilot.next_start(db, now, lambda: None)[0] == {"what": "again"}, i
        db.create_run(f"run_{i}", t)
        db.update_run(f"run_{i}", "pending_approval")
        db.record_approval(f"run_{i}", t)
    assert stock.count(db) == 5 and autopilot.next_start(db, now, lambda: None) == (
        None, "enough finished videos are ahead")
    monkeypatch.setattr(stock, "count", lambda db: 2)
    monkeypatch.setattr(autopilot, "money", lambda *a, **k: "today's limit is used")
    assert autopilot.next_start(db, now, lambda: None) == (None, "today's limit is used")


@pytest.fixture
def batch(db, monkeypatch):
    """/produce 3, its first video in review."""
    topic = db.ranked_topics()[0]["id"]
    db.set_setting("produce_remaining", "2")
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    db.create_run("run_a", topic)
    db.update_run("run_a", "pending_approval")
    db.record_approval("run_a", topic)
    main.note_batch_episode(db, "run_a")
    monkeypatch.setattr(autopilot, "money", lambda *a, **k: "")
    said = []

    def go():
        return main.batch_goes_on(db, lambda text, **k: said.append(text), lambda: None)
    return SimpleNamespace(db=db, go=go, said=said, queued=lambda: json.loads(db.get_setting(
        main.MANUAL_QUEUE_KEY) or "[]"))


@pytest.mark.parametrize("change", ["missing", "stale", "regenerate", "reopened"])
def test_advance_requires_the_same_open_review_at_commit(batch, monkeypatch, change):
    db = batch.db

    def change_during_check(*args):
        if change == "missing":
            with db._conn() as conn:
                conn.execute("DELETE FROM approvals WHERE run_id = 'run_a'")
        elif change == "stale":
            assert db.mark_review_stale("run_a")
        elif change == "regenerate":
            assert db.update_approval_decision("run_a", "regenerate")
        else:
            with db._conn() as conn:
                conn.execute("UPDATE approvals SET revision = revision + 1 WHERE run_id = 'run_a'")
        return ""

    monkeypatch.setattr(autopilot, "money", change_during_check)
    assert not batch.go()
    assert not batch.queued() and db.get_setting("produce_remaining") == "2"


def test_concurrent_approval_and_review_can_queue_only_one_episode(batch, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    db = batch.db
    # Meet before either contender takes the dispatch lock.
    original = main.batch_step
    both = threading.Barrier(2, timeout=15)

    def checked(*args, **kwargs):
        both.wait()
        return original(*args, **kwargs)

    monkeypatch.setattr(main, "batch_step", checked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        earlier = pool.submit(batch.go)
        decision = pool.submit(main.batch_step, db, "approved", lambda *a, **k: None, run_id="run_a")
        assert sorted([earlier.result(timeout=25), decision.result(timeout=25)]) == [False, True]
    assert len(batch.queued()) == 1 and db.get_setting("produce_remaining") == "1"


def test_queue_failure_rolls_back_the_episode_and_counter(batch):
    import sqlite3

    db = batch.db
    with db._conn() as conn:
        conn.execute("CREATE TRIGGER refuse_append BEFORE INSERT ON settings "
                     "WHEN new.key = 'manual-runs-queued' BEGIN SELECT RAISE(ABORT, 'test queue failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="test queue failure"):
        batch.go()
    assert not batch.queued() and db.get_setting("produce_remaining") == "2"
    assert main.batch_owns(db, "run_a")
    with db._conn() as conn:
        conn.execute("DROP TRIGGER refuse_append")
    assert batch.go() and len(batch.queued()) == 1


def test_the_last_queued_job_holds_its_batch_even_when_no_more_remain(batch, monkeypatch):
    db = batch.db
    db.set_setting("produce_remaining", "1")
    started = db.get_setting(main.BATCH_STARTED_KEY)
    assert batch.go() and db.get_setting("produce_remaining") == "0"
    result = main.reserve_batch(db, 2, lambda: pytest.fail("second launch"), lambda: None)
    assert "Nothing new was started" in result and db.get_setting(main.BATCH_STARTED_KEY) == started
    assert len(batch.queued()) == 1
    monkeypatch.setattr(autopilot, "money", lambda *a: "no budget")
    assert not main.review_batch_ready(db, batch.queued()[0], lambda: None)
    monkeypatch.setattr(autopilot, "money", lambda *a: "")
    assert main.review_batch_ready(db, batch.queued()[0], lambda: None)
    db.set_setting(main.BATCH_STARTED_KEY, "another batch")
    assert not main.review_batch_ready(db, batch.queued()[0], lambda: None)


@pytest.mark.parametrize("left", [0, 2])
def test_expiry_includes_the_queued_review_and_preserves_manual_order(batch, left):
    from src import control
    db = batch.db
    old = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
    db.set_setting(main.BATCH_STARTED_KEY, old)
    db.set_setting("produce_remaining", str(left))
    db.set_setting(main.MANUAL_QUEUE_KEY, json.dumps([{"batch": True, "review_batch": old},
                                                    {"resume": "one"}, {"resume": "two"}]))
    assert main.end_expired_batch(db, lambda text, **kw: batch.said.append(text)) == left + 1
    assert main.end_expired_batch(db) == 0
    assert len(batch.said) == 1 and f"{left + 1} episode" in batch.said[0]
    assert control.startable_manual_run(db) == {"resume": "one"}
    assert batch.queued() == [{"resume": "one"}, {"resume": "two"}]
    assert "Producing" in main.reserve_batch(db, 2, lambda: "started", lambda: None)


@pytest.mark.parametrize("started", [None, ""])
@pytest.mark.parametrize("left", [0, 2])
def test_undated_batch_cannot_starve_manual_work_or_block_replacement(db, started, left):
    from src import control
    if started is not None:
        db.set_setting(main.BATCH_STARTED_KEY, started)
    assert db.get_setting(main.BATCH_STARTED_KEY) == started
    db.set_setting("produce_remaining", str(left))
    manual = [{"resume": "one"}, {"resume": "two"}]
    db.set_setting(main.MANUAL_QUEUE_KEY, json.dumps([{"batch": True}, *manual]))
    assert control.startable_manual_run(db) == manual[0]
    assert json.loads(db.get_setting(main.MANUAL_QUEUE_KEY)) == manual
    assert db.get_setting("produce_remaining") == "0"
    assert main.end_expired_batch(db) == 0
    assert "Producing" in main.reserve_batch(db, 2, lambda: "started", lambda: None)


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_an_expired_decided_job_leaves_the_manual_version_first(batch, decision):
    db = batch.db
    db.set_setting("produce_remaining", "1")
    assert main.batch_step(db, decision, lambda *a, **kw: None, run_id="run_a")
    main.queue_manual_run(db, {"content_format": "reel", "resume": "one"})
    db.set_setting(main.BATCH_STARTED_KEY, (datetime.now(UTC) - timedelta(hours=25)).isoformat())
    assert main.startable_manual_run(db)["resume"] == "one"
    assert len(batch.queued()) == 1
    assert "Producing" in main.reserve_batch(db, 2, lambda: "started", lambda: None)


def test_delayed_handoff_preserves_a_completed_episode(batch):
    db = batch.db
    assert main.batch_step(db, "approved", lambda *a, **kw: None, run_id="run_a")
    main.note_batch_episode(db, "run_a")
    assert not main.batch_step(db, "approved", lambda *a, **kw: None, run_id="run_a")
    assert len(batch.queued()) == 1


def test_old_worker_cannot_finish_another_batch(batch):
    db = batch.db
    current = db.get_setting(main.BATCH_STARTED_KEY)
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    assert not main.batch_step(db, "approved", lambda *a, **kw: None, run_id="run_a", launched=True,
                               expected_batch=current)
    assert not batch.queued()


@pytest.mark.parametrize("state", ["recording", "undelivered", "review-lost"])
def test_delivery_can_still_fail_as_the_batch_commits(batch, monkeypatch, state):
    import time
    from src import notifications as notes, review_state
    db = batch.db
    original = db.commit_batch_step

    def failed(*args):
        if state == "recording":
            db.set_setting(review_state.RECORDING + "run_a", str(time.time()))
        else:
            notes.post(db, notes.INFO, state + ":run_a", "Delivery failed")
        return original(*args)

    monkeypatch.setattr(db, "commit_batch_step", failed)
    assert not batch.go() and not batch.queued()
    db.set_setting(review_state.RECORDING + "run_a", "")
    notes.resolve(db, state + ":run_a")
    monkeypatch.setattr(db, "commit_batch_step", original)
    assert batch.go()


def test_superseded_batch_discards_just_its_own_job(batch):
    db = batch.db
    assert batch.go()
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    main.queue_manual_run(db, {"resume": "one"})
    assert main.startable_manual_run(db)["resume"] == "one"
    assert len(batch.queued()) == 1 and db.get_setting("produce_remaining") == "1"


def test_budget_hold_lets_the_requested_version_pass_in_the_bot(batch, monkeypatch):
    from test_rc_regenqueue import _bot
    db = batch.db
    assert batch.go()
    main.queue_manual_run(db, {"content_format": "reel", "resume": "run_b"})
    monkeypatch.setattr(main, "voice_quota_of", lambda *a: lambda: None)
    monkeypatch.setattr(autopilot, "money", lambda *a: "no budget")
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    assert len(bot.launched) == 1 and "run_b" in bot.launched[0]
    assert len(batch.queued()) == 1 and batch.queued()[0]["review_batch"]


@pytest.mark.parametrize("launcher", ["bot", "daemon"])
def test_a_failed_queue_write_never_starts_a_worker_or_leaves_the_slot_busy(db, monkeypatch, launcher):
    from test_rc_regenqueue import _bot, _daemon
    entry = {"content_format": "reel", "extra": None, "resume": None}
    main.queue_manual_run(db, entry)
    with db._conn() as conn:
        conn.execute("CREATE TRIGGER refuse_take BEFORE INSERT ON settings "
                     "WHEN new.key = 'manual-runs-queued' BEGIN SELECT RAISE(ABORT, 'test write refused'); END")
    if launcher == "bot":
        bot = _bot(db, monkeypatch, {"decision": "pending"})
        assert not bot.launched
    else:
        calls = []
        daemon = _daemon(db, monkeypatch, lambda _: calls.append(1), db.ranked_topics()[0]["id"])
        daemon.run(manual=True, queued=True, **entry)
        assert not calls
    assert json.loads(db.get_setting(main.MANUAL_QUEUE_KEY)) == [entry]
    with db._conn() as conn:
        conn.execute("DROP TRIGGER refuse_take")
    if launcher == "bot":
        monkeypatch.undo()
        bot = _bot(db, monkeypatch, {"decision": "pending"})
        assert len(bot.launched) == 1
    else:
        daemon.run(manual=True, queued=True, **entry)
        assert calls == [1]
    assert json.loads(db.get_setting(main.MANUAL_QUEUE_KEY)) == []


def test_failed_worker_creation_restores_the_previous_position(db, monkeypatch):
    from test_rc_regenqueue import _bot, _end_worker
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    bot.trigger()
    for name in ["one", "two"]:
        main.queue_manual_run(db, {"content_format": "reel", "resume": name})
    popen = main.subprocess.Popen

    import threading
    waiting = threading.Event()

    def another():
        waiting.set()
        main.queue_manual_run(db, {"content_format": "reel", "resume": "new"})

    thread = threading.Thread(target=another, daemon=True)

    def refused(command, **kwargs):
        if "main.py" in command:
            thread.start()
            assert waiting.wait(5)
            raise OSError("worker could not be created")
        return popen(command, **kwargs)

    monkeypatch.setattr(main.subprocess, "Popen", refused)
    _end_worker(bot, bot.procs[0])
    thread.join(10)
    assert not thread.is_alive()
    assert [r["resume"] for r in json.loads(db.get_setting(main.MANUAL_QUEUE_KEY))] == ["one", "two", "new"]


@pytest.mark.parametrize("left", [None, 0, 1])
def test_daemon_preserves_the_job_on_process_creation_failure(batch, monkeypatch, left):
    from test_rc_regenqueue import _daemon
    db = batch.db
    if left is None:
        main.queue_manual_run(db, {"content_format": "reel", "resume": "run_b"})
    else:
        db.set_setting("produce_remaining", str(left + 1))
        assert batch.go()
    before = batch.queued()
    worker = main.run_in_worker
    daemon = _daemon(db, monkeypatch, None, db.ranked_topics()[0]["id"])
    jobs = len(daemon.started())
    monkeypatch.setattr(main, "voice_quota_of", lambda *a: lambda: None)
    popen = main.subprocess.Popen

    def fail(cmd, **kw):
        if "main.py" in cmd:
            raise OSError("no process created")
        return popen(cmd, **kw)

    with monkeypatch.context() as launch:
        launch.setattr(main, "run_in_worker", worker)
        launch.setattr(main.subprocess, "Popen", fail)
        daemon.run(manual=True, queued=True, **before[0])
    assert batch.queued() == before and len(daemon.started()) == jobs
    if left is not None:
        assert db.get_setting("produce_remaining") == str(left)
    daemon.run(manual=True, queued=True, **before[0])
    assert before[0] not in batch.queued()


def test_supervision_failure_does_not_put_a_started_job_back(db, monkeypatch):
    from test_rc_regenqueue import _daemon
    main.queue_manual_run(db, {"content_format": "reel", "resume": "run_b"})
    entry = json.loads(db.get_setting(main.MANUAL_QUEUE_KEY))[0]
    daemon = _daemon(db, monkeypatch, None, db.ranked_topics()[0]["id"])

    def lost(*a, **kw):
        assert kw["dispatch"](lambda: True)
        raise OSError("worker already started")

    monkeypatch.setattr(main, "run_in_worker", lost)
    daemon.run(manual=True, queued=True, **entry)
    assert not json.loads(db.get_setting(main.MANUAL_QUEUE_KEY))


@pytest.mark.parametrize("started,kind", [
    (False, "first"), (False, "single"), (False, "resume"),
    (True, "first"), (True, "single"), (True, "middle"), (True, "last"), (True, "resume"),
])
def test_worker_loss_never_silently_strands_a_batch_or_replays_an_uncertain_job(
        db, monkeypatch, started, kind):
    from test_rc_regenqueue import _daemon
    topic = db.ranked_topics()[0]["id"]
    daemon = _daemon(db, monkeypatch, None, topic)
    last, queued = kind in ("single", "last"), kind in ("middle", "last")
    is_batch = kind != "resume"
    if is_batch:
        db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
        db.set_setting("produce_remaining", "0" if last else "2")
    if queued:
        main.queue_manual_run(db, {"content_format": "reel", "batch": True})

    def fail(*args, **kw):
        if started:
            assert kw["dispatch"](lambda: True)
            raise OSError("lost worker after creation")
        raise main.WorkerNotStarted("no worker")

    monkeypatch.setattr(main, "run_in_worker", fail)
    daemon.run(manual=True, batch=is_batch, resume=None if is_batch else "run_b", queued=queued)
    pending = json.loads(db.get_setting(main.MANUAL_QUEUE_KEY) or "[]")
    assert not daemon.started()
    assert any(("could not confirm" if started else "could not start") in s.lower() for s in daemon.said)
    if is_batch and not started:
        # The daemon accepted this first request. Only a confirmed failure to spawn can leave it parked.
        assert len(pending) == 1 and pending[0]["batch"]
        assert db.get_setting("produce_remaining") == ("0" if last else "2")
        assert not main.reserve_batch(db, 2, lambda: "started", lambda: None).done
        return
    assert not pending
    if is_batch:
        assert db.get_setting("produce_remaining") == "0"
        assert "Producing" in main.reserve_batch(db, 2, lambda: "started", lambda: None)


def test_stopping_a_batch_retires_its_waiting_jobs_but_keeps_requested_versions(batch):
    db = batch.db
    main.queue_manual_run(db, {"content_format": "reel", "resume": "one"})
    main.queue_manual_run(db, {"content_format": "reel", "batch": True})
    main.queue_manual_run(db, {"content_format": "reel", "resume": "two"})
    assert not main.batch_step(db, "crashed", lambda *a, **kw: None, launched=True)
    assert [item["resume"] for item in batch.queued()] == ["one", "two"]
    assert "Producing" in main.reserve_batch(db, 2, lambda: "started", lambda: None)


def test_closed_reviews_never_hide_the_last_two_blockers(batch, ways):
    db = batch.db
    for i in range(6):
        finished(db, f"run_closed_{i}", ways, "new")
        if i >= 2:
            assert db.mark_review_stale(f"run_closed_{i}")
    assert stock.none_passes(db)
    assert not batch.go() and not batch.queued()


def test_launch_says_when_a_batch_can_continue(db):
    reply = main.reserve_batch(db, 3, lambda: "Started.", lambda: None)
    assert "can start while you review" in reply and "nothing posts without your approval" in reply


def test_produce_goes_on_while_its_last_video_waits_for_you(batch):
    assert batch.go() and [q["batch"] for q in batch.queued()] == [True]
    assert batch.db.get_setting("produce_remaining") == "1"
    assert not batch.go()   # once
    assert not main.batch_step(batch.db, "approved", lambda *a, **k: None, run_id="run_a")   # nor at your decision
    assert len(batch.queued()) == 1
    approval = batch.db.get_approval("run_a")
    assert approval["decision"] == "pending" and batch.db.get_run("run_a")["status"] == "pending_approval"


@pytest.mark.parametrize("brake", ["paused", "making", "money", "rejected", "ahead"])
def test_what_your_decision_protected_still_holds_the_batch(batch, monkeypatch, brake):
    if brake in ("paused", "making"):
        from src import control
        batch.db.set_setting(control.PAUSED_KEY if brake == "paused" else control.MAKING_PAUSED_KEY, "true")
    elif brake == "money":
        monkeypatch.setattr(autopilot, "money", lambda *a, **k: "today's limit is used")
    elif brake == "rejected":
        monkeypatch.setattr(autopilot, "rejected", lambda *a: 2)
    else:
        monkeypatch.setattr(stock, "ahead", lambda db, checked=True: (["r1", "r2", "r3"], ["r4", "r5"]))
    assert not batch.go() and not batch.queued()
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    assert main.batch_step(batch.db, "approved", lambda *a, **k: None, run_id="run_a")   # then as before: your decision
    assert len(batch.queued()) == 1


def finished(db, name, ways, way):
    """A finished Reel in review, `way`: where its review stands (review_state)."""
    with db._conn() as conn:
        topic = conn.execute("SELECT id FROM topics ORDER BY id").fetchone()[0]
    db.create_run(name, topic)
    db.update_run(name, "pending_approval")
    db.record_approval(name, topic)
    ways[name] = way


@pytest.fixture
def ways(monkeypatch):
    from src import review_state as rs
    said = {}
    monkeypatch.setattr(rs, "state", lambda db, run: rs.State(said.get(run, rs.READY)))
    monkeypatch.setattr(stock, "hold", lambda db, run: "" if said.get(run, rs.READY) == rs.READY else "Blocked")
    return said


def test_blocked_reviews_are_no_videos_ahead(batch, ways):
    """28 December 2026: every finished video stood blocked, and /produce took them for enough."""
    for i in range(5):
        finished(batch.db, f"run_b{i}", ways, "new")
    finished(batch.db, "run_good", ways, "ready")
    assert stock.count(batch.db) == 2 and not stock.batch_ahead(batch.db)   # run_a and run_good
    assert batch.go()


@pytest.mark.parametrize("newest, stops", [
    (["new", "new"], True), (["ready", "new", "new"], True), (["new", "new", "ready"], False), (["new"], False),
    (["new", "text"], False)])   # oldest first; "text": approvable after a step of yours
def test_no_more_are_made_when_the_last_ones_were_all_blocked(db, ways, newest, stops):
    for i, way in enumerate(newest):
        finished(db, f"run_{i}", ways, way)
    assert bool(stock.none_passes(db)) is stops


def test_what_the_last_blocked_ones_stop_is_said_on_status_and_your_decision_ends_it(batch, ways, monkeypatch):
    db, now = batch.db, datetime.now(UTC)
    for i in range(2):
        finished(db, f"run_{i}", ways, "new")
    assert not batch.go() and not batch.queued()
    db.set_setting(autopilot.LIVE, "1")
    autopilot.looked(db, now, stock.none_passes(db))
    assert "the checks blocked each of the last 2 videos" in autopilot.line(db, now)
    db.update_approval_decision("run_1", "rejected")
    db.update_run("run_1", "rejected")
    assert stock.none_passes(db) == ""


@pytest.mark.parametrize("by_itself", [True, False])
def test_a_topic_that_crashed_is_not_made_again_at_once(db, by_itself, monkeypatch):
    if by_itself:
        # The daemon records the running release at startup. A crash *before* a new release is parked.
        monkeypatch.setattr("src.release_info.release_label", lambda: "v1.0.0-rc104")
        db.set_setting(autopilot.LIVE, "1")
        recovery.release_seen(db, datetime.now(UTC) - timedelta(minutes=1))
    first = db.ranked_topics()[0]["id"]
    db.create_run("run_x", first)
    db.update_run("run_x", "failed", error=INTERRUPTED_ERROR)
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'queued', last_run_id = 'run_x' WHERE id = ?", (first,))
    if by_itself:
        recovery.sweep(db)   # the launcher does so before the next run chooses (main.production_run)
        assert recovery.record(db, first)["state"] == recovery.AGAIN
    ranked = db.ranked_topics()
    assert ranked[-1]["id"] == first and ranked[-1]["resting"]
    if not by_itself:
        db.bump_topic(first)
        assert db.ranked_topics()[0]["id"] == first
