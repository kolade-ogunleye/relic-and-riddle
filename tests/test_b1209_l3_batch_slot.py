"""Post-RC batch 2026-12-09, lane L3 (batch, queue and run slot), each seen on dev that day:
1. /produce stopped at its first failed episode ("Voiceover is 41.1s; too short").
2. A restart resumed a batch episode's review (#60); its approval never continued the batch.
3. A dry-run approval sent its topic back to the queue with its old Bump, ahead of fresh topics.
4. A dry-run approval held the run slot through its 10-minute Undo window.
5. A review wait held the run lock for up to 12 h: /produce and other runs waited on it.
6. A Regenerate while paused waited in the queue with the slot free."""
import html
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import config, control
from src.telegram_bot import HANDED_OFF
from test_rc_regenqueue import _daemon, _join_review_waits, _stand_in_handler


def _batch(db, remaining, started=None):
    db.set_setting("produce_remaining", str(remaining))
    db.set_setting(main.BATCH_STARTED_KEY, (started or datetime.now(UTC)).isoformat())


def _run(db, run_id, topic, status="pending_approval", error=None):
    db.create_run(run_id, topic)
    db.update_run(run_id, status, error=error)
    if status == "pending_approval":
        db.record_approval(run_id, topic)


def _queue(db):
    return json.loads(db.get_setting(control.MANUAL_QUEUE_KEY) or "[]")


def _topics(db):
    return [t["id"] for t in db.list_all_topics()]


class Said(list):
    def __call__(self, text, **kw):
        self.append((str(text), kw))


# ------------------------------------------------------------------------------------------------- 1. failures
def test_1_a_failed_episode_is_said_with_its_reason_and_the_batch_goes_on(db):
    _batch(db, 4)
    t1, t2, _ = _topics(db)
    _run(db, "run_a", t1, "failed", error="RuntimeError: Voiceover is 41.1s; too short")
    said = Said()
    assert main.batch_step(db, "failed", said, run_id="run_a", launched=True) is True
    assert db.get_setting("produce_remaining") == "3"
    assert _queue(db) == [{"content_format": "reel", "extra": None, "resume": None, "batch": True}]
    (text, kw), = said
    assert "Batch episode failed" in text and html.escape(db.run_label("run_a")) in text
    assert ": Voiceover is 41.1s; too short. The batch goes on" in text   # the exception's class is not said
    assert "goes on" in text and kw["group"] == "runs"
    # a decided episode ends the streak; a different failure is its own
    _run(db, "run_b", t2, "simulated")
    assert main.batch_step(db, "simulated", said, run_id="run_b", launched=True) is True
    assert db.get_setting(main.BATCH_FAILURES_KEY) == ""
    assert "Next episode of the batch is queued (2 more after it)" in said[-1][0]


def test_1_the_same_failure_three_times_in_a_row_stops_the_batch(db):
    _batch(db, 10)
    t1, t2, t3 = _topics(db)
    said = Said()
    for i, (topic, seconds) in enumerate(((t1, "41.1"), (t2, "39.8"), (t3, "40.2"))):
        _run(db, f"run_{i}", topic, "failed", error=f"RuntimeError: Voiceover is {seconds}s; too short")
        queued = main.batch_step(db, "failed", said, run_id=f"run_{i}", launched=True)
        assert queued is (i < main.BATCH_SAME_FAILURE_LIMIT - 1)
    assert db.get_setting("produce_remaining") == "0"
    text, kw = said[-1]
    assert "Batch stopped" in text and "the same failure 3 times in a row" in text
    assert kw["key"] == "batch-stopped" and kw["group"] == "needs" and "8 episode(s) were not started" in text


@pytest.mark.parametrize("status", ["crashed", "queue_empty", "preflight_failed", "held", "cancelled"])
def test_1_a_systemic_outcome_stops_the_batch_and_says_why(db, status):
    _batch(db, 3)
    said = Said()
    assert main.batch_step(db, status, said, launched=True) is False
    assert db.get_setting("produce_remaining") == "0" and _queue(db) == []
    assert said[-1][0].startswith("⚠️ <b>Batch stopped</b>: " + main.BATCH_STOPS[status].split(" (")[0])


def test_1_the_daemon_goes_on_after_a_failed_episode(db, tmp_path, monkeypatch):
    topic = _topics(db)[0]
    _batch(db, 2)

    def during(captured):
        _run(db, "run_short", topic, "failed", error="RuntimeError: Voiceover is 41.1s; too short")
        return {"status": "failed", "error": "RuntimeError: Voiceover is 41.1s; too short"}
    d = _daemon(db, monkeypatch, during, topic)
    d.jobs.clear()
    d.run(manual=True, batch=True)                                      # the batch's episode fails
    assert any("Batch episode failed" in s and "Voiceover is 41.1s" in s for s in d.said)
    (job,) = d.started()                                                # the next topic starts at once
    assert job["batch"] is True and job["queued"] is True and db.get_setting("produce_remaining") == "1"


def test_1_a_daily_run_or_a_render_never_moves_the_batch(db, tmp_path, monkeypatch):
    topic = _topics(db)[0]
    _batch(db, 2)
    d = _daemon(db, monkeypatch, lambda captured: {"status": "failed", "error": "x"}, topic)
    d.jobs.clear()
    d.run(content_format="dual")                                        # the daily run
    d.run(manual=True)                                                  # a Render
    assert db.get_setting("produce_remaining") == "2" and _queue(db) == []


# ----------------------------------------------------------------------------------------- bot mode stand-in
def _bot(db, monkeypatch, approval):
    """main.py bot up to its first poll, offline (as test_rc_regenqueue._bot), with the review wait's
    request_approval given, /produce captured, and each worker's result file written by the test (_end)."""
    threads, timers, launched, procs, captured = [], [], [], [], {}

    class FakeThread:
        def __init__(self, *a, target=None, args=(), name=None, daemon=None, **k):
            self.target, self.args, self.name = target, args, name

        def start(self):
            threads.append(self)
    fake_threading = SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    fake_threading.Thread = FakeThread
    fake_threading.Timer = lambda seconds, function, *a, **k: SimpleNamespace(start=lambda: timers.append(function))
    monkeypatch.setattr(main, "threading", fake_threading)
    real_popen = main.subprocess.Popen

    def popen(cmd, **k):
        if "main.py" not in cmd:
            return real_popen(cmd, **k)
        proc = SimpleNamespace(pid=30000 + len(procs), returncode=None, cmd=cmd)
        proc.poll = lambda: proc.returncode
        launched.append(cmd)
        procs.append(proc)
        return proc

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, produce=kwargs.get("produce_batch"))
        return _stand_in_handler()
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: True,
                          poll_once=lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt),
                          notify=lambda text, *a, **k: captured.setdefault("said", []).append(str(text)),
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = SimpleNamespace(telegram_bot=bot, db=db, topic_engine=None,
                                  audio_engine=SimpleNamespace(voice_quota=lambda: None), post_due=lambda: None,
                                  confirm_posted=None, confirm_not_posted=None, simulate_publish=None,
                                  request_approval=approval, rerender_refusal=lambda run_id: None)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "start_post_ticker", lambda coord, bot, stop=None: None)
    monkeypatch.setattr(main, "resume_reviews", lambda coord, follow, waits, **k: captured.setdefault("follow", follow))
    monkeypatch.setattr(main.subprocess, "Popen", popen)
    monkeypatch.setattr(main.worker_deadline, "supervise", lambda proc, *a: ("", "", False))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a, **k: [])
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["bot"]) == 0
    captured.setdefault("said", [])
    return SimpleNamespace(threads=threads, timers=timers, launched=launched, procs=procs, **captured)


def _end(bot, proc, result=None, rc=0):
    """The worker writes its result file and exits; its monitor runs, then the timers it leaves (the drain)."""
    if result is not None:
        path = proc.cmd[proc.cmd.index("--result-file") + 1]
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f)
    proc.returncode = rc
    monitor = next(t for t in bot.threads if t.name == "worker-monitor" and t.args[0] is proc)
    monitor.target(*monitor.args)
    for start in list(bot.timers):
        bot.timers.remove(start)
        start()


def _waits(bot):
    return [t for t in bot.threads if t.name == "review-wait"]


def test_1_the_bot_goes_on_after_a_failed_episode_and_stops_on_a_crash(db, monkeypatch):
    topic = _topics(db)[0]
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "pending"})
    assert "Producing 3" in str(bot.produce(3)) and len(bot.launched) == 1
    _run(db, "run_short", topic, "failed", error="RuntimeError: Voiceover is 41.1s; too short")
    _end(bot, bot.procs[0], {"status": "failed", "error": "RuntimeError: Voiceover is 41.1s; too short"}, rc=1)
    assert any("Batch episode failed" in s for s in bot.said)
    assert len(bot.launched) == 2 and db.get_setting("produce_remaining") == "1"   # the next topic, at once
    _end(bot, bot.procs[1], None, rc=3221225477)                                    # a native crash: no result
    assert db.get_setting("produce_remaining") == "0" and "makes the video crashed" in bot.said[-1]


# ------------------------------------------------------------------------------- 2. a restart and the batch
def test_2_a_restarted_bot_continues_the_batch_at_its_resumed_episodes_decision(db, monkeypatch):
    """#60: the restart resumed the batch episode's review (no record: its wait began before the restart), and the
    approval at 14:56 left produce_remaining at 1 with nothing started."""
    t1, t2, _ = _topics(db)
    _batch(db, 1, started=datetime.now(UTC) - timedelta(hours=1))
    _run(db, "run_60", t1)
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "approved", "status": "simulated"})
    bot.follow("run_60", resend=False)                                  # resume_reviews at startup
    _waits(bot)[-1].target()
    assert len(bot.launched) == 1 and db.get_setting("produce_remaining") == "0"
    assert any("Next episode of the batch is queued" in s for s in bot.said)


def test_2_a_recorded_episode_continues_even_when_a_newer_render_exists(db, monkeypatch):
    t1, t2, _ = _topics(db)
    _batch(db, 2)
    _run(db, "run_60", t1)
    main.note_batch_episode(db, "run_60")                               # its worker handed the review over
    _run(db, "run_61", t2)                                              # a Render made since, its review open
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "rejected", "status": "rejected"})
    bot.follow("run_61", resend=False)
    _waits(bot)[-1].target()
    assert bot.launched == [] and db.get_setting("produce_remaining") == "2"   # the Render is not the batch's
    bot.follow("run_60", resend=False)
    _waits(bot)[-1].target()
    assert len(bot.launched) == 1 and db.get_setting("produce_remaining") == "1"
    bot.follow("run_60", resend=False)                                  # a second wait on it (a Resend): once only
    _waits(bot)[-1].target()
    assert db.get_setting("produce_remaining") == "1"


@pytest.mark.parametrize("forgotten", ["older_run", "expired_batch"])
def test_2_a_forgotten_batch_is_never_continued_by_a_resumed_review(db, monkeypatch, forgotten):
    """2026-10-28: rejecting a 2-day-old Richat card, after a resumed review wait, started a forgotten batch's last
    episode. The guard stays: an old run, or a batch older than BATCH_MAX_HOURS, moves nothing."""
    t1 = _topics(db)[0]
    _run(db, "run_richat", t1)
    if forgotten == "older_run":
        time.sleep(0.01)
        _batch(db, 1)                                                   # the batch began after that card
    else:
        _batch(db, 1, started=datetime.now(UTC) - timedelta(hours=main.BATCH_MAX_HOURS + 1))
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "rejected", "status": "rejected"})
    bot.follow("run_richat", resend=False)
    _waits(bot)[-1].target()
    assert bot.launched == [] and _queue(db) == []
    # rc84 item 7: an expired batch has ended, so its counter is cleared; a live one keeps its episode to start
    assert db.get_setting("produce_remaining") == ("0" if forgotten == "expired_batch" else "1")


def test_2_a_regenerated_episode_still_moves_the_batch(db):
    t1, t2, _ = _topics(db)
    _batch(db, 2)
    _run(db, "run_60", t1)
    main.note_batch_episode(db, "run_60")
    assert main.batch_step(db, "regenerate", Said(), run_id="run_60") is False   # waits for the new version
    _run(db, "run_61", t2)                                              # some other topic's run
    _run(db, "run_62", t1)                                              # the new version of the episode
    main.record_version(db, "run_62", {"from_run": "run_60"})           # as its worker records it
    assert not main.batch_owns(db, "run_61") and main.batch_owns(db, "run_62")
    assert main.batch_step(db, "simulated", Said(), run_id="run_62") is True


# ------------------------------------------------------------------------------- 3. a dry run's requeue
def test_3_a_dry_runs_requeue_drops_its_bump_so_fresh_topics_go_first(db, monkeypatch, tmp_path):
    from src import publisher, release
    from src.topic_engine import TopicEngine
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", False, raising=False)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    monkeypatch.setattr(release, "require_release", lambda run, dry_run=False: None)
    t1, t2, t3 = _topics(db)
    assert db.bump_topic(t3) and db.get_next_topic()["id"] == t3
    for name in ("master.mp4", "cover.jpg"):
        (tmp_path / name).write_bytes(b"offline fixture")
    db.create_run("run_y", t3)
    db.update_run("run_y", "pending_approval", master_video_path=tmp_path / "master.mp4",
                  thumbnail_cover_path=tmp_path / "cover.jpg", thumbnail_grid_path=tmp_path / "cover.jpg",
                  script_payload={"title": "Fixture", "caption": "Checked fixture", "topic_id": t3})
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, coord.publisher = db, publisher.MetaPublisher(db=db, publishers=[])
    coord.topic_engine = TopicEngine(db)
    coord.topic_engine.record_status(t3, "in_production", run_id="run_y")
    assert coord.publish_run("run_y", dry_run=True)["status"] == "simulated"
    topic = db.get_topic_by_id(t3)
    assert topic["status"] == "queued" and topic["priority"] == 0
    assert db.get_next_topic()["id"] != t3                              # behind the topics not made yet


def test_3_a_live_or_published_topic_keeps_its_priority(db):
    t1 = _topics(db)[0]
    db.bump_topic(t1)
    db.record_topic_status(t1, "published", run_id=None)
    db.clear_bump(t1)                                                   # only a queued topic is touched
    assert db.get_topic_by_id(t1)["priority"] > 0


# ------------------------------------------------------------------------------- 4. the Undo window
def test_4_the_decision_hook_runs_before_the_undo_window(db, monkeypatch):
    t1 = _topics(db)[0]
    _run(db, "run_u", t1)
    db.update_approval_decision("run_u", "approved", decided_by="card")
    order = []
    monkeypatch.setattr(main, "undone_before_acting", lambda *a, **k: order.append("undo window") or False)
    me = SimpleNamespace(db=db, _approval_window=lambda: 60,
                         telegram_bot=SimpleNamespace(wait_for_decision=lambda *a, **k: "approved"),
                         REVIEW_ACTED_PREFIX=main.PipelineCoordinator.REVIEW_ACTED_PREFIX,
                         _refused_for_good=main.PipelineCoordinator._refused_for_good)
    decision, _ = main.PipelineCoordinator._decide_review(me, "run_u", lambda d: order.append("acted"),
                                                          on_decided=lambda d: order.append(f"hook:{d}"))
    assert decision == "approved" and order == ["hook:approved", "undo window", "acted"]


def test_4_the_batchs_next_episode_starts_while_the_undo_window_runs(db, monkeypatch):
    """A dry-run Approve on #60 held the slot for 10 minutes. The Undo still reopens the review (nothing is simulated
    or booked before the window ends), and the next episode no longer waits for it."""
    t1 = _topics(db)[0]
    _batch(db, 2)
    _run(db, "run_60", t1)
    main.note_batch_episode(db, "run_60")
    seen = {}

    def approval(run_id, on_decided=None, **k):
        on_decided("approved")                                          # tapped: the Undo window starts now
        seen["launched_in_window"] = len(bot.launched)
        return {"decision": "approved", "status": "simulated"}          # the window ended; acted on
    bot = _bot(db, monkeypatch, approval)
    bot.follow("run_60", resend=False)
    _waits(bot)[-1].target()
    assert seen["launched_in_window"] == 1 and len(bot.launched) == 1   # started inside the window, once
    assert db.get_setting("produce_remaining") == "1"


# ------------------------------------------------------------------------------- 5. the review wait and the slot
def test_5_a_launchers_worker_hands_its_reel_review_over_at_once(db, monkeypatch):
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "attempt")
    assert abs(main.review_hand_off_at(db, True) - time.time()) < 5
    assert main.review_hand_off_at(db, False) is None                   # a documentary's review: no daemon schedule
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "")
    assert main.review_hand_off_at(db, True) is None                    # the command line keeps its own wait
    t1 = _topics(db)[0]
    _run(db, "run_h", t1)
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "attempt")
    asked = {}
    me = SimpleNamespace(db=db, _approval_window=lambda: 60, REVIEW_ACTED_PREFIX="review-acted:",
                         telegram_bot=SimpleNamespace(wait_for_decision=lambda run_id, window, hand_off_at=None: (
                             asked.update(at=hand_off_at) or HANDED_OFF)))
    assert main.PipelineCoordinator._decide_review(me, "run_h", pytest.fail, hand_off=True) == (HANDED_OFF, None)
    assert asked["at"] <= time.time()


def test_5_the_workers_result_says_it_handed_its_review_over_and_exits_cleanly(monkeypatch, tmp_path):
    result = tmp_path / "result.json"
    coordinator = SimpleNamespace(telegram_bot=SimpleNamespace(), run_cycle=lambda *a, **k: {
        "status": "pending_approval", "decision": "pending", "handed_off": True, "run_id": "run_h"})
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "apply_reuse_options", lambda coord, args: None)
    assert main.main(["run", "--result-file", str(result)]) == 0
    assert json.loads(result.read_text(encoding="utf-8")) == {"status": "pending_approval", "run_id": "run_h",
                                                              "handed_off": True}


def test_5_the_bot_follows_a_handed_over_review_and_the_slot_is_free_meanwhile(db, monkeypatch):
    """/produce, a Render and the batch's own next episode waited for up to 12 h behind an open review."""
    t1 = _topics(db)[0]
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "pending"})
    assert "Producing 2" in str(bot.produce(2))
    _run(db, "run_h", t1)
    _end(bot, bot.procs[0], {"status": "pending_approval", "run_id": "run_h", "handed_off": True})
    assert [t.args for t in _waits(bot)] == [()] and len(bot.launched) == 1   # the bot waits on the review
    assert json.loads(db.get_setting(main.BATCH_EPISODE_KEY))["run_id"] == "run_h"
    assert getattr(bot.trigger(), "done", False) is True and len(bot.launched) == 2   # a Render starts at once
    assert db.get_setting("produce_remaining") == "1"                   # the batch waits for the decision


def test_5_the_daemon_drains_after_a_slot_hand_off_and_keeps_quiet_about_it(db, tmp_path, monkeypatch):
    t1 = _topics(db)[0]
    _run(db, "run_60", t1, status="rejected")
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--regenerate-from", "run_60", "--topic-id", t1]})
    calls = []

    def during(captured):
        calls.append(1)
        return {"status": "pending_approval", "handed_off": True, "run_id": "run_x"} if len(calls) == 1 else None
    d = _daemon(db, monkeypatch, during, t1, approval=lambda run_id, **k: {"decision": "pending"})
    d.jobs.clear()
    d.run(manual=True)                                                  # hands its review over, far from the daily
    _join_review_waits()
    (job,) = d.started()
    assert job["extra"][1] == "run_60"                                  # the queued version starts now
    assert not any("still waits for your review" in s for s in d.said)


# ------------------------------------------------------------------------------- 6. Regenerate while paused
def test_6_a_regenerate_while_paused_starts_when_the_slot_is_free_and_a_batch_waits(db, monkeypatch, tmp_path):
    t1 = _topics(db)[0]
    db.set_setting(control.PAUSED_KEY, "true")
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "regenerate", "topic_id": t1})
    _run(db, "run_57", t1)
    bot.follow("run_57", resend=False)
    _waits(bot)[-1].target()
    assert len(bot.launched) == 1 and "--regenerate-from" in bot.launched[0]   # it was queued until /resume
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    main.queue_manual_run(db, {"content_format": "reel", "batch": True})   # a batch's next episode, while paused
    _end(bot, bot.procs[0], {"status": "simulated", "run_id": "run_58"})  # the slot frees; the drain looks
    assert len(bot.launched) == 1 and control.queue_wait_reason(db, _queue(db)[0]) == "paused (/resume starts it)"
    version = {"content_format": "reel", "extra": ["--regenerate-from", "run_57", "--topic-id", t1]}
    assert control.queue_wait_reason(db, version) is None                # a version is held by an install only


# =============================================================================== round 2 (independent review)
def test_r2_f1_an_edit_while_a_run_is_being_made_calls_no_checker(db, tmp_path, monkeypatch):
    """The free tier stays serial: with the slot free while a review is open, an Edit on review N while N+1 is being
    made would fact-check alongside N+1's calls. It is refused, said, and goes through once the run has finished."""
    from tests.test_telegram_release_safety import ready_review
    ready_review(db, tmp_path)
    before = db.get_run("review")["script_payload"]
    checked = []
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db = db
    coordinator.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    coordinator._verify_final_copy = lambda payload, topic, **kw: checked.append(payload["caption"])
    coordinator.telegram_bot = SimpleNamespace(_strip_buttons=lambda mid: None, send_approval_request=lambda *a: None)
    monkeypatch.setattr("src.release.write_release_report", lambda run: {"checks": []})
    _run(db, "run_next", _topics(db)[1], "producing")                  # the batch's next episode, being made
    db.set_active_progress("run_next", "The next episode", 3, 10)
    assert coordinator.edit_copy("review", {"caption": "New wording."}) == main.EDIT_WAITS_FOR_RUN
    assert checked == [] and db.get_run("review")["script_payload"] == before
    db.clear_active_progress()
    coordinator.edit_copy("review", {"caption": "New wording."})
    assert len(checked) == 1 and checked[0].startswith("New wording.")


@pytest.mark.parametrize("published", [1, 0])
def test_r2_f2_a_launcher_approve_keeps_a_published_topic_published(db, published):
    """Every bot review is acted on by the launcher now: a dry-run Approve of a new version of a published topic
    sent it back to the queue (previous_status was the default "queued")."""
    t1 = _topics(db)[0]
    with db._conn() as conn:
        conn.execute("UPDATE topics SET times_published = ? WHERE id = ?", (published, t1))
    _run(db, "run_p", t1)
    seen = {}
    me = SimpleNamespace(db=db, _settle_decision=pytest.fail,
                         _after_approval=lambda run_id, dry_run=False, previous_status="queued": seen.update(
                             previous=previous_status, dry_run=dry_run),
                         _decide_review=lambda run_id, act, on_decided=None: ("approved", act("approved")))
    main.PipelineCoordinator._request_approval(me, "run_p", True, False)
    assert seen == {"previous": "published" if published else "queued", "dry_run": True}


def _paused_queue(db, t1):
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    db.set_setting(control.PAUSED_KEY, "true")
    main.queue_manual_run(db, {"content_format": "reel", "batch": True})        # the batch's next episode first
    version = {"content_format": "reel", "extra": ["--regenerate-from", "run_57", "--topic-id", t1]}
    main.queue_manual_run(db, version)                                          # a Regenerate behind it
    return version


def test_r2_f3_the_bot_starts_the_version_behind_a_paused_batch_episode(db, monkeypatch):
    t1 = _topics(db)[0]
    bot = _bot(db, monkeypatch, lambda run_id, **k: {"decision": "pending"})
    bot.trigger()                                                       # a Render holds the slot
    _paused_queue(db, t1)
    _end(bot, bot.procs[0], {"status": "simulated", "run_id": "run_r"})   # the slot frees
    assert len(bot.launched) == 2 and "--regenerate-from" in bot.launched[1]
    assert [e.get("batch") for e in _queue(db)] == [True]               # the episode waits for /resume


def test_r2_f3_the_daemon_starts_the_version_behind_a_paused_batch_episode(db, tmp_path, monkeypatch):
    t1 = _topics(db)[0]
    version = _paused_queue(db, t1)
    d = _daemon(db, monkeypatch, None, t1)
    d.jobs.clear()
    d.run(manual=True)                                                  # a run ends; the drain looks
    (job,) = d.started()
    assert job["extra"] == version["extra"]                             # it leaves the queue once its run starts
    assert _queue(db)[0].get("batch") is True                           # the episode waits for /resume


def test_r2_f4_updates_wait_for_a_decision_being_acted_on(db, monkeypatch):
    t1 = _topics(db)[0]
    _run(db, "run_a", t1)
    db.update_approval_decision("run_a", "approved", decided_by="card")
    monkeypatch.setattr(main, "undone_before_acting", lambda *a, **k: False)
    monkeypatch.setattr("src.maintenance.apply_allowed", lambda: True)
    me = SimpleNamespace(db=db, _approval_window=lambda: 60,
                         telegram_bot=SimpleNamespace(wait_for_decision=lambda *a, **k: "approved"),
                         REVIEW_ACTED_PREFIX=main.PipelineCoordinator.REVIEW_ACTED_PREFIX,
                         _refused_for_good=main.PipelineCoordinator._refused_for_good)
    seen = {}

    def act(decision):
        seen["busy"] = main.ACTING.busy()
        seen["reply"] = str(main.apply_updates_reply(main.ACTING.busy() and main.UPDATES_ACTING,
                                                     lambda: pytest.fail("updates started mid-act")))
        with pytest.raises(RuntimeError):
            with main.ACTING.updating():
                pass
    main.PipelineCoordinator._decide_review(me, "run_a", act)
    assert seen["busy"] is True and seen["reply"] == main.UPDATES_ACTING and not main.ACTING.busy()
    # and a decision read while updates are applied is acted on once they are done
    gate, order = main.ActingGate(), []

    def decide():
        with gate.acting():
            order.append("acted")
    with gate.updating():
        waiter = threading.Thread(target=decide)
        waiter.start()
        waiter.join(0.3)
        order.append("updated")
    waiter.join(60)
    assert order == ["updated", "acted"]


def test_r2_f5_a_systemic_fault_naming_each_topic_stops_the_batch(db):
    _batch(db, 10)
    said = Said()
    names = (("Petra", "req_ab12cd34ef"), ("Nazca Lines", "req_9fe0d1c2b3"), ("Göbekli Tepe", "req_77aa00ffcd"))
    for i, (topic, (title, request)) in enumerate(zip(_topics(db), names, strict=True)):
        with db._conn() as conn:
            conn.execute("UPDATE topics SET title = ? WHERE id = ?", (title, topic))
        _run(db, f"run_{i}", topic, "failed", error=f"ProviderError: Gemini failed (request {request}) on "
                                                     f"{title}'s fact sheet; photo pool for {topic} not ready")
        assert main.batch_step(db, "failed", said, run_id=f"run_{i}", launched=True) is (i < 2)
    assert "the same failure 3 times in a row" in said[-1][0] and db.get_setting("produce_remaining") == "0"


def test_r2_f5_different_http_statuses_are_different_failures(db):
    _batch(db, 10)
    said = Said()
    for i, (topic, code) in enumerate(zip(_topics(db), (429, 500, 429), strict=True)):
        _run(db, f"run_{i}", topic, "failed", error=f"ProviderError: HTTP {code} from the voice provider")
        assert main.batch_step(db, "failed", said, run_id=f"run_{i}", launched=True) is True
    assert db.get_setting("produce_remaining") == "7"
    assert main.failure_signature("ValueError: bad value") != main.failure_signature("KeyError: bad value")


def test_r2_f6_a_run_less_failed_episode_never_lets_the_daily_run_count_as_the_batchs(db):
    _batch(db, 3)
    said = Said()
    assert main.batch_step(db, "failed", said, launched=True, error="RuntimeError: no topic id") is True   # no run
    _run(db, "run_daily", _topics(db)[0])                               # the daily run, newest and after the start
    assert not main.batch_owns(db, "run_daily")
    assert main.batch_step(db, "simulated", said, run_id="run_daily") is False
    assert db.get_setting("produce_remaining") == "2"


def test_r2_a_review_the_sweep_acted_on_before_the_wait_still_moves_the_batch_quietly(db, monkeypatch):
    t1 = _topics(db)[0]
    _batch(db, 2)
    _run(db, "run_h", t1)
    main.note_batch_episode(db, "run_h")                                # the worker handed its review over
    request = main.PipelineCoordinator._request_approval                # the real precondition (ReviewSettled)

    def approval(run_id, **k):                                          # meanwhile the sweep acted on the Approve
        db.update_run(run_id, "simulated")
        return request(SimpleNamespace(db=db), run_id, False, False)
    bot = _bot(db, monkeypatch, approval)
    bot.follow("run_h", resend=False)
    _waits(bot)[-1].target()
    assert not any("Couldn't resume" in s for s in bot.said)
    assert len(bot.launched) == 1 and db.get_setting("produce_remaining") == "1"


# =============================================================================== round 3 (re-review R2-1)
@pytest.mark.parametrize("status, error", [
    ("failed", RuntimeError("Release blocked: the credit lines check failed")),   # the gate refused the Approve
    ("approved", ValueError("Topic 01_topic is not ready to publish")),          # publish_run raised after approved
    ("publish_unknown", RuntimeError("Instagram did not say whether it posted")),
])
@pytest.mark.parametrize("launcher", ["bot", "daemon"])
def test_r3_a_wait_that_fails_while_acting_is_still_said(db, tmp_path, monkeypatch, launcher, status, error):
    """The operator approves, nothing posts: the wait's own failure is never taken for "settled elsewhere", although
    the run's status has moved on."""
    t1 = _topics(db)[0]
    _run(db, "run_h", t1)

    def approval(run_id, **k):
        db.update_run(run_id, status)
        raise error
    if launcher == "bot":
        bot = _bot(db, monkeypatch, approval)
        bot.follow("run_h", resend=False)
        _waits(bot)[-1].target()
        said = bot.said
    else:
        def during(captured):                                           # the review wait, run where the test says
            captured["follow"]("run_h", resend=False)
            captured["threads"][-1].target()
        d = _daemon(db, monkeypatch, during, t1, approval=approval)
        d.jobs.clear()
        d.run(manual=True)
        said = d.said
    assert any(html.escape(str(error)) in s for s in said)   # rc102: in the words of where the run stands now
