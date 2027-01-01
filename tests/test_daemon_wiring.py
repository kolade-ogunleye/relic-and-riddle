"""
tests/test_daemon_wiring.py
===========================
The daemon must register every job it relies on, and other commands must not.
"""

from types import SimpleNamespace

import pytest

import main


def _stand_in_handler():
    """A command handler stand-in with the real one's start-up hook (TG-G3 K1: main calls it at each bot start)."""
    def handler(command, args):
        return ""
    handler.resume_kept_undos = lambda: 0
    return handler


class FakeScheduler:
    instances = []

    def __init__(self, *args, **kwargs):
        self.jobs = []
        FakeScheduler.instances.append(self)

    def add_job(self, func, trigger=None, **kwargs):
        self.jobs.append((func, trigger, kwargs))
        return SimpleNamespace(next_run_time=None)

    def start(self):
        raise KeyboardInterrupt  # stop at once; the daemon treats this as a clean shutdown


@pytest.fixture
def daemon_env(monkeypatch):
    FakeScheduler.instances.clear()
    import apscheduler.schedulers.blocking as blocking
    monkeypatch.setattr(blocking, "BlockingScheduler", FakeScheduler)
    posted = []
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False,
                          notify=lambda *a, **k: None, show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    store = SimpleNamespace(get_setting=lambda key, default=None: default)
    coordinator = SimpleNamespace(telegram_bot=bot, db=store, topic_engine=None,
                                  audio_engine=SimpleNamespace(voice_quota=lambda: None),
                                  post_due=lambda: posted.append(1),
                                  confirm_posted=None, confirm_not_posted=None, simulate_publish=None)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", lambda *a, **k: _stand_in_handler())
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    return posted


def test_daemon_registers_scheduled_posting(daemon_env, monkeypatch):
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = FakeScheduler.instances[-1].jobs
    interval_jobs = [(f, t, k) for f, t, k in jobs if t == "interval" and k.get("minutes") == 1]
    # each minute: the posting pass, corrected slides still to be drawn or said (rc102), and the Facebook posts you
    # asked another one for (rc100: Swap)
    assert [f.__name__ for f, _, _ in interval_jobs] == ["post_due", "slide_fixes", "swap_fb_posts"]
    interval_jobs[0][0]()  # the registered job publishes due posts
    assert daemon_env == [1]


def test_daemon_skips_posting_job_when_scheduling_is_off(daemon_env, monkeypatch):
    monkeypatch.setattr(main, "POST_SCHEDULING", False)
    assert main.main(["daemon", "--time", "07:00"]) == 0
    assert not [t for _, t, k in FakeScheduler.instances[-1].jobs if t == "interval" and k.get("minutes") == 1]


def test_scheduled_posting_holds_while_paused(daemon_env, monkeypatch):
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "is_paused", lambda db: True)
    main.main(["daemon", "--time", "07:00"])
    job = next(f for f, t, k in FakeScheduler.instances[-1].jobs if t == "interval" and k.get("minutes") == 1)
    job()
    assert daemon_env == []


def test_update_command_does_not_touch_a_scheduler(monkeypatch):
    from src import maintenance
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(maintenance, "check", lambda: SimpleNamespace(applicable=[], updates=[]))
    monkeypatch.setattr(maintenance, "report_text", lambda plan: "no updates")
    assert main.main(["update"]) == 0


@pytest.mark.parametrize("status, code", [("simulated", 0), ("failed", 1)])
def test_test_command_reports_its_own_outcome(monkeypatch, capsys, status, code):
    class FakeCoordinator:
        def run_cycle(self, *a, **k):
            return {"status": status, "master_video": "m.mp4", "thumbnails": [], "stories": [], "carousel": []}
    monkeypatch.setattr(main, "PipelineCoordinator", FakeCoordinator)
    assert main.main(["test"]) == code
    assert "usage:" not in capsys.readouterr().out  # no help text after a run


def test_test_suite_cannot_write_repository_data(db):
    from src import config, music
    from src.control import make_command_handler
    assert config.BASE_DIR not in config.ISSUES_DIR.parents
    assert config.BASE_DIR not in music.LIBRARY.parents
    make_command_handler(db, lambda: None, lambda: "")("issue", "sandbox check")
    assert list(config.ISSUES_DIR.glob("iss_*.md"))


def _bot_mode(monkeypatch, daemon_env, scheduling):
    """Starts `main.py bot` until its first poll; returns (trigger_run, ticker calls)."""
    monkeypatch.setattr(main, "POST_SCHEDULING", scheduling)
    captured, tickers = {}, []

    def handler(db, schedule_text, trigger_run, **kwargs):
        captured["trigger"] = trigger_run
        return _stand_in_handler()

    def stop(handler):
        raise KeyboardInterrupt

    coordinator = main.PipelineCoordinator()
    coordinator.telegram_bot.is_configured = lambda: True
    coordinator.telegram_bot.poll_once = stop
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "PipelineDatabase", lambda: SimpleNamespace())
    monkeypatch.setattr(main, "start_post_ticker", lambda coord, bot, stop=None: tickers.append(coord))
    assert main.main(["bot"]) == 0
    return captured["trigger"], tickers


@pytest.mark.parametrize("scheduling", [True, False])
def test_bot_run_books_slots_when_scheduling_is_on(daemon_env, monkeypatch, scheduling):
    launched = []
    trigger, tickers = _bot_mode(monkeypatch, daemon_env, scheduling)
    monkeypatch.setattr(main.subprocess, "Popen", lambda cmd, **k: launched.append(cmd) or SimpleNamespace(
        pid=1, poll=lambda: None, communicate=lambda **kw: ("", ""), returncode=0))
    trigger()
    assert ("--schedule-posts" in launched[0]) is scheduling
    assert len(tickers) == (1 if scheduling else 0)  # bot mode posts what it books


def test_the_bot_loop_s_background_loops_end_with_it_and_never_turn_on_a_sleep_that_returns_at_once(
        daemon_env, monkeypatch):
    """rc88: bot mode's scheduled posting and review sweep slept on time.sleep in loops with no end, and its account
    rechecks waited on a stop nobody set, so all three outlived the bot loop that started them. A later test's stand-in
    for time.sleep (one that returns at once, as tests stub the planner's retry wait) then made a stranded sweep turn
    without a pause: one pytest-xdist worker sat on a carousel test for over 15 minutes and grew past 12 GB. The three
    now wait on one event that is set when the bot loop ends, however it ends."""
    import threading
    import time as time_module

    turns = []

    def returns_at_once(seconds):   # the stand-in: a background loop calling it would turn without a pause
        if threading.current_thread() is not threading.main_thread():
            turns.append(threading.current_thread().name)
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(time_module, "sleep", returns_at_once)
    coordinator = main.PipelineCoordinator()
    coordinator.telegram_bot.is_configured = lambda: True
    coordinator.telegram_bot.poll_once = lambda handler: (_ for _ in ()).throw(KeyboardInterrupt)
    monkeypatch.setattr(main, "PipelineDatabase", lambda: SimpleNamespace())
    loops = {"post-due", "review-sweep", "account-rechecks"}
    started, start = [], threading.Thread.start

    def recorded(self):   # only once start() has returned: a thread recorded earlier, by a start still under way in
        start(self)       # another thread, cannot be joined yet ("cannot join thread before it is started")
        started.append(self)
    monkeypatch.setattr(threading.Thread, "start", recorded)
    assert main.main(["bot"]) == 0                                   # the real ticker, sweep and rechecks
    ours = [t for t in list(started) if t.name in loops]             # any other thread is not this test's subject
    assert {t.name for t in ours} == loops
    for t in ours:
        t.join(5)
    assert [t.name for t in ours if t.is_alive()] == []              # each ended with the loop
    assert turns == [] and daemon_env == []                          # none turned on the stand-in


def test_run_command_schedules_only_when_asked(monkeypatch):
    made = []

    class FakeCoordinator:
        def __init__(self, **kw):
            made.append(kw)
            self.telegram_bot = SimpleNamespace()

        def run_cycle(self, *a, **k):
            return {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", FakeCoordinator)
    main.main(["run", "--dry-run"])
    main.main(["run", "--dry-run", "--schedule-posts"])
    assert made == [{}, {"schedule_posts": True}]


def test_daemon_dry_run_posts_only_promoted_runs(daemon_env, monkeypatch):
    # A dry-run daemon registered no posting job at all; now it runs the posting pass for runs the operator
    # promoted with "Post for real" and nothing else (2026-10-24).
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    assert main.main(["daemon", "--time", "07:00", "--dry-run"]) == 0
    jobs = [f for f, t, k in FakeScheduler.instances[-1].jobs if t == "interval" and k.get("minutes") == 1]
    assert [f.__name__ for f in jobs] == ["post_due", "slide_fixes", "swap_fb_posts"]    # only the first posts
    jobs[0]()
    assert daemon_env == [1]                                    # the posting pass ran...
    assert main.PipelineCoordinator().only_promoted is True     # ...and it posts only promoted runs


@pytest.mark.parametrize("dry", [True, False])
def test_a_run_started_from_the_bot_is_a_dry_run_unless_switched_off(daemon_env, monkeypatch, dry):
    # A Render in the development bot started a live run: Approve & Post would have published.
    from src import config
    monkeypatch.setattr(config, "BOT_RUNS_DRY", dry)
    launched = []
    trigger, _ = _bot_mode(monkeypatch, daemon_env, False)
    monkeypatch.setattr(main.subprocess, "Popen", lambda cmd, **k: launched.append(cmd) or SimpleNamespace(
        pid=1, poll=lambda: None, communicate=lambda **kw: ("", ""), returncode=0))
    reply = trigger()
    assert ("--dry-run" in launched[0]) is dry
    assert reply.done is True
    assert reply == ("🎬 Test run started (PID 1). Follow progress here." if dry else
                     "🎬 Production run started (PID 1). Follow progress here.")


def _daemon_run(monkeypatch, daemon_env, result, dry_run=True):
    """Starts the daemon, then fires its daily job with the worker returning `result`."""
    calls, notes, cleared = [], [], []
    monkeypatch.setattr(main, "run_in_worker", lambda fmt, **kw: calls.append((fmt, kw)) or dict(result))
    monkeypatch.setattr(main, "ping_healthcheck", lambda: notes.append("ping"))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda db, te=None: [])  # startup: nothing orphaned
    main.main(["daemon", "--time", "07:00"] + (["--dry-run"] if dry_run else []))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda db, te=None: cleared.append(db) or ["run_x"])
    coordinator = main.PipelineCoordinator()
    coordinator.telegram_bot.notify = lambda text, *a, **k: notes.append(text)
    daily = next(f for f, t, _ in FakeScheduler.instances[-1].jobs if t not in ("interval", None) and getattr(f, "__name__", "") == "production_run")
    daily(content_format="dual")
    return calls, notes, cleared


@pytest.mark.parametrize("mode", ["making_paused", "scheduler_paused"])
@pytest.mark.parametrize("where", ["upcoming", "line", "judgement", "search", "sheets"])
def test_the_night_rechecks_pause_before_starting_another_topic(daemon_env, db, monkeypatch, mode, where, tmp_path):
    import contextlib

    from src import asset_pipeline as ap
    from src import cadence, env_sync, image_review, topic_intake as ti

    coord = main.PipelineCoordinator()
    coord.db = db
    coord.audio_engine.eleven_key = ""
    topics = [{"id": f"night_{i}", "title": f"Night topic {i}"} for i in range(6)]
    jobs = []
    states = {t["id"]: ti.Intake(ti.IN if i < 3 else ti.UNMEASURED) for i, t in enumerate(topics)}

    def record(kind):
        jobs.append(kind)
        if kind == where:
            db.set_setting(mode, "true")
        return True

    monkeypatch.setattr(db, "ranked_topics", lambda *a, **k: topics)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(main, "ping_healthcheck", lambda: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(env_sync, "sync_on_start", lambda: "")
    monkeypatch.setattr(ti, "choose", lambda *a, **k: (topics, states))
    monkeypatch.setattr(ti, "to_look_at", lambda ts, *a: (ts, []) if where == "judgement" else ([], []))
    monkeypatch.setattr(ti, "due_for_search", lambda ts, *a: ts)
    monkeypatch.setattr(ti, "pictures", lambda *a: ti.Intake(ti.SHORT))
    monkeypatch.setattr(ti, "say_rule", lambda *a: None)
    monkeypatch.setattr(ap, "ASSETS_DIR", tmp_path)
    monkeypatch.setattr(ap, "documentary_step_fits", lambda *a: True)
    monkeypatch.setattr(ap, "documentary_refresh_pick", lambda *a: None)
    monkeypatch.setattr(ap, "documentary_space_notice", lambda *a: None)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda: None)
    monkeypatch.setattr(ap, "search_rests", lambda: False)
    monkeypatch.setattr(ap, "ensure_pool", lambda t, *a, **k: record("upcoming" if t in topics[:3] else "search"))
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **k: {"status": record("judgement")})
    monkeypatch.setattr(main, "look_for_a_line", lambda *a: record("line"))
    monkeypatch.setattr(main, "prebuild_sheets", lambda *a, **k: record("sheets"))
    monkeypatch.setattr(main, "ideas_job", lambda *a, **k: record("ideas"))
    monkeypatch.setattr(cadence, "check", lambda *a: record("cadence"))
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs.clear()
    target = next(f for f, *_ in FakeScheduler.instances[-1].jobs
                  if getattr(f, "__name__", "") == "prebuild_fact_sheets")
    target()
    assert where in jobs and jobs[jobs.index(where):] == [where]


@pytest.mark.parametrize("pause, expected", [("making", 1), ("all", 0)])
def test_making_pause_keeps_the_due_booking_and_one_manual_render_independent(
        daemon_env, db, monkeypatch, pause, expected):
    from datetime import UTC, datetime, timedelta

    from src import autopilot, cadence, control, day_worker, env_sync, stock, today

    coord = main.PipelineCoordinator()
    coord.db = db
    db.set_setting("making_paused" if pause == "making" else "scheduler_paused", "true")
    db.create_run("finished", "01_topic")
    db.update_run("finished", "scheduled")
    due = datetime.now(UTC) - timedelta(minutes=1)
    booking = db.add_scheduled_post("finished", "reel", due.isoformat(), [])
    posts, started, background = [], [], []

    def post_due():
        for post in db.list_scheduled_posts(("pending",)):
            if datetime.fromisoformat(post["due_at"]) <= datetime.now(UTC):
                posts.append(post["id"])

    coord.post_due = post_due
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "is_paused", control.is_paused)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(main, "not_started", lambda *a: None)
    from src import asset_pipeline, idea_pool, topic_intake

    coord.audio_engine.eleven_key = ""
    monkeypatch.setattr(asset_pipeline, "documentary_space_notice", lambda *a: None)
    monkeypatch.setattr(topic_intake, "choose", lambda *a: ([], {}))
    monkeypatch.setattr(asset_pipeline, "documentary_refresh_pick", lambda *a: None)
    monkeypatch.setattr(topic_intake, "say_rule", lambda *a: None)
    monkeypatch.setattr(idea_pool, "auto", lambda db: True)

    def forbidden(*args, **kwargs):
        pytest.fail("A pause must prevent automatic background work")

    monkeypatch.setattr(topic_intake, "look_for_pictures", forbidden)
    monkeypatch.setattr(asset_pipeline, "ensure_pool", forbidden)
    monkeypatch.setattr(main, "look_for_a_line", forbidden)
    monkeypatch.setattr(main, "ideas_job", forbidden)
    monkeypatch.setattr(cadence, "check", forbidden)
    monkeypatch.setattr(main, "prebuild_sheets", lambda *a, **k: background.append("night"))
    monkeypatch.setattr(env_sync, "sync_on_start", lambda: "")
    monkeypatch.setattr(stock, "target", lambda *a: 0)
    monkeypatch.setattr(stock, "full", lambda *a: False)
    monkeypatch.setattr(today, "waiting", lambda *a: None)
    monkeypatch.setattr(autopilot, "active", lambda db: True)
    monkeypatch.setattr(autopilot, "tend", lambda *a: None)
    monkeypatch.setattr(day_worker, "step", lambda *a: background.append("day"))
    monkeypatch.setattr(cadence, "plan_second", lambda *a: background.append("second"))
    monkeypatch.setattr(autopilot, "next_start", lambda *a: (background.append("own"), ""))

    def worker(fmt, **kw):
        started.append((fmt, kw.get("extra")))
        return {"status": "simulated"}

    monkeypatch.setattr(main, "run_in_worker", worker)
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = {getattr(job, "__name__", ""): job for job, _, _ in FakeScheduler.instances[-1].jobs}
    jobs["post_due"]()
    assert posts == [booking] * expected
    jobs["production_run"]()
    jobs["production_run"](waited=True)
    jobs["own_start"]()
    jobs["day_work"]()
    jobs["second_episode"]()
    assert started == [] and not background
    jobs["prebuild_fact_sheets"]()
    jobs["check_ideas"]()
    assert not background
    args = ["--topic-id", "02_topic"]
    jobs["production_run"](manual=True, extra=args)
    assert started == [("reel", args)] and not db.get_setting(autopilot.LOG)
    assert db.get_run("finished")["status"] == "scheduled"


@pytest.mark.parametrize("lane", ["first", "queued", "daily", "second", "own", "manual"])
@pytest.mark.parametrize("event", ["full", "making", "clear"])
def test_a_pause_during_daemon_worker_setup_precedes_dispatch_and_counting(
        daemon_env, db, monkeypatch, lane, event):
    _daemon_dispatch(db, monkeypatch, lane, event)


@pytest.mark.parametrize("lane", ["first", "queued"])
@pytest.mark.parametrize("event", ["expired", "replaced", "old_on_entry"])
def test_an_old_daemon_callback_never_claims_the_replacement_batch(daemon_env, db, monkeypatch, lane, event):
    _daemon_dispatch(db, monkeypatch, lane, event)


@pytest.mark.parametrize("event", ["cancelled", "lost", "spawn_error"])
def test_daemon_rechecks_the_exact_queue_request_before_opening_a_worker(daemon_env, db, monkeypatch, event):
    _daemon_dispatch(db, monkeypatch, "queued", event)


@pytest.mark.parametrize("lane", ["first", "queued", "manual_queue", "daily", "second", "own"])
@pytest.mark.parametrize("event", ["spawn_error", "setup_error"])
def test_a_failed_worker_launch_is_left_for_the_periodic_check(daemon_env, db, monkeypatch, lane, event):
    _daemon_dispatch(db, monkeypatch, lane, event)


@pytest.mark.parametrize("change", ["replaced", "expired", "kept"])
def test_failed_first_launch_only_retains_the_same_live_reservation(db, change):
    from datetime import UTC, datetime, timedelta

    from src import control

    stamp = datetime.now(UTC)
    request = {"batch": True, "content_format": "reel"}
    if change == "expired":
        stamp -= timedelta(days=2)
    current = stamp + timedelta(seconds=1) if change == "replaced" else stamp
    db.set_setting(control.BATCH_STARTED_KEY, current.isoformat())
    db.set_setting(control.BATCH_REMAINING_KEY, "2")
    control.queue_manual_run(db, {"content_format": "reel", "resume": "older"})
    for _ in range(2):
        assert control.keep_first_batch(db, request, stamp.isoformat()) == (change == "kept")
    assert db.get_setting(control.BATCH_STARTED_KEY) == current.isoformat()
    assert db.get_setting(control.BATCH_REMAINING_KEY) == "2"
    assert control.startable_manual_run(db)["resume"] == "older"
    assert control.remove_manual_run(db, {"content_format": "reel", "resume": "older"})
    assert bool(control.startable_manual_run(db)) == (change == "kept")


@pytest.mark.parametrize("event", ["stock_clear", "stock_replaced", "stock_added"])
def test_stock_check_only_closes_the_daily_wait_it_counted_for(daemon_env, db, monkeypatch, event):
    _daemon_dispatch(db, monkeypatch, "daily", event)


@pytest.mark.parametrize("status", ["scheduled", "rejected", "cancelled", "preflight_failed"])
def test_a_finished_worker_never_settles_the_new_order_after_releasing_its_slot(
        daemon_env, db, monkeypatch, status):
    from src import control, env_sync

    captured = {}

    def commands(*args, **kwargs):
        captured.update(kwargs)
        return _stand_in_handler()

    coord = main.PipelineCoordinator()
    coord.db = db
    monkeypatch.setattr(main, "make_command_handler", commands)
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(env_sync, "sync_on_start", lambda: "")
    monkeypatch.setattr(main, "run_in_worker", lambda *a, **k: {"status": status})
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = FakeScheduler.instances[-1].jobs
    jobs.clear()
    produce = captured["produce_batch"]
    assert "Producing 1" in produce(1)
    callback, _, job = jobs.pop()
    accepted = []

    def reserve_after_release(*args):
        accepted.append(produce(3))
        return None

    monkeypatch.setattr(main, "launch_run_id", reserve_after_release)
    callback(**job["kwargs"])
    assert len(accepted) == 1 and "Producing 3" in accepted[0]
    assert db.get_setting(control.BATCH_STARTED_KEY) != job["kwargs"]["batch_at"]
    assert db.get_setting(control.BATCH_REMAINING_KEY) == "2"
    assert not control.startable_manual_run(db)
    assert len([f for f, _, _ in jobs if f == callback]) == 1
    assert not main._batch_setting(db, main.BATCH_EPISODE_KEY)


@pytest.mark.parametrize("parked", [True, False])
@pytest.mark.parametrize("status", ["scheduled", "rejected", "cancelled"])
def test_an_unstarted_batch_never_adopts_a_different_worker(db, parked, status):
    from src import control

    assert "Producing 3" in main.reserve_batch(db, 3, lambda: "accepted", lambda: None)
    stamp = db.get_setting(control.BATCH_STARTED_KEY)
    if parked:
        assert control.keep_first_batch(db, {"batch": True, "content_format": "reel"}, stamp)
    pending = db.get_setting(control.MANUAL_QUEUE_KEY)
    db.create_run("other", "01_topic")
    notices = []
    assert not main.batch_step(db, status, lambda *a, **k: notices.append(a), run_id="other")
    assert not notices and db.get_setting(control.BATCH_REMAINING_KEY) == "2"
    assert db.get_setting(control.MANUAL_QUEUE_KEY) == pending
    assert not main.batch_owns(db, "other")
    assert not main._batch_setting(db, main.BATCH_EPISODE_KEY)
    main.handoff_batch_review(db, "other", False, None)
    main.handoff_batch_review(db, "stale", True, "prior-order")
    assert not main._batch_setting(db, main.BATCH_EPISODE_KEY)
    main.handoff_batch_review(db, "ours", True, stamp)
    assert main.batch_owns(db, "ours") and not main.batch_owns(db, "other")


def test_batch_worker_claim_survives_a_restart_before_handoff(db, monkeypatch):
    from src import config, control

    assert "Producing 3" in main.reserve_batch(db, 3, lambda: "accepted", lambda: None)
    stamp = db.get_setting(control.BATCH_STARTED_KEY)
    entry = {"batch": True, "content_format": "reel"}

    def record(conn):
        return main.record_batch_launch(db, conn, stamp, "attempt-1")

    with pytest.raises(OSError):
        control.launch_if_current(db, entry, False, stamp, lambda: (_ for _ in ()).throw(OSError()), record=record)
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "attempt-1")
    db.create_run("unrelated", "01_topic")
    main.claim_run(db, "unrelated")
    assert not main.batch_owns(db, "unrelated")
    assert control.launch_if_current(db, entry, False, stamp, lambda: True, record=record)
    db.create_run("ours", "01_topic")
    main.claim_run(db, "ours")
    main.release_run(db, "ours")
    db.create_run("later", "01_topic")
    monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", "another")
    main.claim_run(db, "later")
    assert main.batch_owns(db, "ours") and not main.batch_owns(db, "later")
    assert main.batch_step(db, "rejected", lambda *a, **k: None, run_id="ours")
    main.handoff_batch_review(db, "ours", True, stamp)
    assert not main.batch_step(db, "rejected", lambda *a, **k: None, run_id="ours")


@pytest.mark.parametrize("second,skip", [(True, False), (False, True), (True, True)])
def test_restart_follows_the_current_claim_even_before_handoff(db, monkeypatch, second, skip):
    from src import config, control

    assert "Producing 3" in main.reserve_batch(db, 3, lambda: "accepted", lambda: None)
    stamp = db.get_setting(control.BATCH_STARTED_KEY)
    entry = {"batch": True, "content_format": "reel"}
    notices = []

    def launch(attempt, queued, fail=False):
        def spawn():
            if fail:
                raise OSError("no worker")
            return True

        assert control.launch_if_current(
            db, entry, queued, stamp, spawn,
            record=lambda conn: main.record_batch_launch(db, conn, stamp, attempt),
        )
        monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", attempt)

    def claim(run, topic):
        db.create_run(run, topic)
        main.claim_run(db, run)
        main.release_run(db, run)

    def reject(run):
        return main.batch_step(db, "rejected", lambda *args, **kwargs: notices.append(args), run_id=run)

    launch("first", False)
    if second:
        claim("previous", "01_topic")
        main.handoff_batch_review(db, "previous", True, stamp)
        assert reject("previous")
        settled = db.get_setting(main.BATCH_EPISODE_KEY)
        with pytest.raises(OSError, match="no worker"):
            launch("failed", True, fail=True)
        assert db.get_setting(main.BATCH_EPISODE_KEY) == settled
        assert not reject("previous")
        launch("second", True)
        assert not reject("previous")
    if skip:
        claim("skipped", "01_topic")
        db.update_run("skipped", "failed", error="too few sources")
    claim("current", "02_topic")
    main.claim_batch_launch(db, "stray", "unrelated")
    assert main.batch_owns(db, "current")
    if skip:
        assert not reject("skipped")
    if second:
        main.handoff_batch_review(db, "previous", True, stamp)
        main.handoff_batch_review(db, "previous", True, stamp, attempt="first")
        assert not main.batch_step(db, "cancelled", pytest.fail, run_id="previous", launched=True,
                                   batch_at=stamp, attempt="first")
        assert not reject("previous")
    assert reject("current")
    assert not main.batch_step(db, "cancelled", pytest.fail, run_id="current", launched=True,
                               batch_at=stamp, attempt="second" if second else "first")
    main.handoff_batch_review(db, "current", True, stamp)
    assert not reject("current")
    assert db.get_setting(control.BATCH_REMAINING_KEY) == ("0" if second else "1")
    assert len(notices) == (2 if second else 1)
    assert control.startable_manual_run(db) == {**entry, "extra": None, "resume": None}
    assert control.remove_manual_run(db, entry)
    assert not control.startable_manual_run(db)


def test_refusal_restores_the_previous_dispatch_and_legacy_reviews_still_work(db):
    from datetime import UTC, datetime
    from src import control

    start = datetime.now(UTC).isoformat()
    db.set_setting(control.BATCH_STARTED_KEY, start)
    db.set_setting("produce_launch", "previous")
    assert "already in progress" in main.reserve_batch(db, 3, lambda: "already in progress", lambda: None)
    assert db.get_setting("produce_launch") == "previous"
    assert db.get_setting(control.BATCH_STARTED_KEY) == start
    db.set_setting(control.BATCH_REMAINING_KEY, "2")
    db.create_run("old_review", "01_topic")
    assert main.batch_owns(db, "old_review")


@pytest.mark.parametrize("size", [1, 3])
def test_reservation_rechecks_an_episode_parked_after_the_first_queue_read(db, monkeypatch, size):
    from datetime import UTC, datetime
    from src import control

    first = datetime.now(UTC).isoformat()
    db.set_setting(control.BATCH_STARTED_KEY, first)
    db.set_setting(control.BATCH_REMAINING_KEY, "0")
    parked, launched = [], []
    get = db.get_setting

    def read(key, *args, **kwargs):
        value = get(key, *args, **kwargs)
        if key == control.MANUAL_QUEUE_KEY and not parked:
            parked.append(True)
            assert control.keep_first_batch(db, {"batch": True, "content_format": "reel"}, first)
        return value

    monkeypatch.setattr(db, "get_setting", read)
    answer = main.reserve_batch(db, size, lambda: launched.append(True) or "started", lambda: None)
    assert parked and not launched and not answer.done
    assert db.get_setting(control.BATCH_STARTED_KEY) == first
    assert control.startable_manual_run(db)["batch"]


@pytest.mark.parametrize("remaining", [1, 3])
def test_counter_and_queued_episode_commit_together(db, monkeypatch, remaining):
    from datetime import UTC, datetime
    from src import control

    stamp = datetime.now(UTC).isoformat()
    db.set_setting(control.BATCH_STARTED_KEY, stamp)
    db.set_setting(control.BATCH_REMAINING_KEY, str(remaining))
    append = control._append_request
    visible = []

    def enqueue(conn, entry):
        visible.append(db.get_setting(control.BATCH_REMAINING_KEY))
        return append(conn, entry)

    monkeypatch.setattr(control, "_append_request", enqueue)
    assert main.batch_step(db, "scheduled", lambda *a, **k: None, launched=True)
    assert visible == [str(remaining)]
    assert db.get_setting(control.BATCH_REMAINING_KEY) == str(remaining - 1)
    assert control.startable_manual_run(db)["batch"]


@pytest.mark.parametrize("other", ["waited", "stale_batch", "no_other", "pause", "pause_replaced", "expired"])
def test_only_the_accepted_first_callback_can_give_up_its_batch(daemon_env, db, monkeypatch, other):
    from datetime import UTC, datetime, timedelta

    from src import control, env_sync, today

    captured = {}

    def commands(*args, **kwargs):
        captured.update(kwargs)
        return _stand_in_handler()

    coord = main.PipelineCoordinator()
    coord.db = db
    coord.audio_engine.eleven_key = ""
    monkeypatch.setattr(main, "make_command_handler", commands)
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(env_sync, "sync_on_start", lambda: "")
    monkeypatch.setattr(main, "run_in_worker", lambda *a, **k: pytest.fail("unexpected launch"))
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = FakeScheduler.instances[-1].jobs
    jobs.clear()
    produce = captured["produce_batch"]
    assert "Producing 1" in produce(1)
    assert len(jobs) == 1
    callback, _, job = jobs[0]
    args = job["kwargs"]
    first = db.get_setting(control.BATCH_STARTED_KEY)
    assert args["batch_at"] == first
    if other == "waited":
        today.wait(db, None)
        callback(waited=True)
    elif other == "stale_batch":
        callback(**{**args, "batch_at": "a replaced reservation"})
    elif other == "expired":
        db.set_setting(control.BATCH_STARTED_KEY, (datetime.now(UTC) - timedelta(days=2)).isoformat())
        assert "Producing 3" in produce(3)
        callback(**args)
        assert getattr(produce(1), "done", True) is False
        assert len(jobs) == 2
        return
    elif other.startswith("pause"):
        def pause(store):
            if other == "pause_replaced":
                later = datetime.fromisoformat(first) + timedelta(days=1)
                store.set_setting(control.BATCH_STARTED_KEY, later.isoformat())
            return True
        monkeypatch.setattr(main, "making_paused", pause)
        callback(**args)
        if other == "pause_replaced":
            assert not control.startable_manual_run(db)
            return
        assert control.startable_manual_run(db)["batch"]

    assert getattr(produce(3), "done", True) is False
    assert db.get_setting(control.BATCH_STARTED_KEY) == first
    assert db.get_setting(control.BATCH_REMAINING_KEY) == "0"
    assert len(jobs) == 1


def _daemon_dispatch(db, monkeypatch, lane, event):
    import json
    from datetime import UTC, datetime, timedelta
    from pathlib import Path

    from src import autopilot, cadence, control, env_sync, stock, today
    from src.db import PipelineDatabase

    coord = main.PipelineCoordinator()
    coord.db = db
    coord.audio_engine.eleven_key = ""
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(env_sync, "sync_on_start", lambda: "")
    monkeypatch.setattr(stock, "full", lambda *a: False)
    problems = []
    monkeypatch.setattr(main, "say_run_not_begun", lambda *a: problems.append(a))
    monkeypatch.setattr(main, "say_worker_crash", lambda *args: None)
    monkeypatch.setattr(main.config, "run_deadline_limits", lambda *a: (60, 120))
    monkeypatch.setattr(main.worker_deadline, "supervise", lambda *a: ("", "", False))
    assert main.main(["daemon", "--time", "07:00"]) == 0
    scheduled = next(f for f, t, _ in FakeScheduler.instances[-1].jobs
                     if t not in ("interval", None) and getattr(f, "__name__", "") == "production_run")
    now = datetime.now(UTC)
    other = PipelineDatabase(db.db_path)
    if event.startswith("stock_"):
        # The counter can take long enough for another writer to replace the queued run.
        later = now + timedelta(days=1)
        if event != "stock_added":
            today.wait(db, now)

        def count(db):
            if event != "stock_clear":
                today.wait(other, later)
            return 5

        monkeypatch.setattr(autopilot, "active", lambda *a: True)
        monkeypatch.setattr(stock, "full", lambda *a: True)
        monkeypatch.setattr(stock, "count", count)
        monkeypatch.setattr(main, "run_in_worker", lambda *a, **k: pytest.fail("full stock must not launch"))
        scheduled(waited=event != "stock_added")
        assert autopilot.day(other, now)["full"] == 5
        assert today.waiting(other) == (None if event == "stock_clear" else later)
        return
    failed = event in ("setup_error", "spawn_error")
    batch = lane in ("queued", "first")
    if batch:
        start = now if event != "old_on_entry" else now - timedelta(days=2)
        db.set_setting(control.BATCH_STARTED_KEY, start.isoformat())
        db.set_setting(control.BATCH_REMAINING_KEY, "2" if failed else "0")
    entry = {"batch": True, "content_format": "reel"}
    if lane == "queued":
        control.queue_manual_run(db, entry)
    if lane == "manual_queue":
        control.queue_manual_run(db, {"content_format": "reel", "resume": "reserved"})
    options = {"daily": {}, "manual": {"manual": True}, "own": {"own": {"what": "again"}},
               "manual_queue": {"manual": True, "queued": True, "resume": "reserved"},
               "second": {"second": {"topic": "01_topic", "slot": "afternoon"}},
               "queued": {"manual": True, "queued": True, "batch": True}, "first": {"manual": True, "batch": True}}
    prepared, launched = [], []
    original = main.subprocess.Popen

    def prepare():
        prepared.append(event)
        if event == "setup_error":
            raise OSError("simulated setup failure")
        if event in ("full", "making"):
            other.set_setting(control.PAUSED_KEY if event == "full" else control.MAKING_PAUSED_KEY, "true")
        elif event in ("cancelled", "lost"):
            other.set_setting(control.MANUAL_QUEUE_KEY, "[]")
            if event == "lost":
                control.queue_manual_run(other, {"resume": "unrelated", "content_format": "reel"})
        elif event in ("expired", "replaced"):
            at = now + (timedelta(seconds=1) if event == "replaced" else -timedelta(days=2))
            other.set_setting(control.BATCH_STARTED_KEY, at.isoformat())
        return {}

    def spawn(cmd, **kwargs):
        if "main.py" not in cmd:
            return original(cmd, **kwargs)
        launched.append(cmd)
        if event == "spawn_error":
            raise OSError("simulated worker launch failure")
        Path(cmd[cmd.index("--result-file") + 1]).write_text('{"status":"simulated"}', encoding="utf-8")
        return SimpleNamespace(pid=123, returncode=0)

    monkeypatch.setattr(main.worker_deadline, "launch_options", prepare)
    monkeypatch.setattr(main.subprocess, "Popen", spawn)
    deferred = FakeScheduler.instances[-1].jobs
    deferred.clear()
    scheduled(**options[lane])
    if event != "old_on_entry":
        assert prepared == [event]
    ran = event == "clear" or lane == "manual"
    assert len(launched) == int(ran or event == "spawn_error")
    if lane in ("daily", "second", "own"):
        assert len(autopilot.day(other, now)["starts"]) == int(ran)
    if lane == "second":
        assert bool(other.get_setting(cadence.SECOND)) == ran
    if lane == "daily" and not ran:
        assert not other.get_setting(today.STARTED_KEY)
    jobs = json.loads(other.get_setting(control.MANUAL_QUEUE_KEY) or "[]")
    if event == "lost":
        assert [item.get("resume") for item in jobs] == ["unrelated"]
    elif batch:
        retained = failed or event in ("full", "making") or (event == "replaced" and lane == "queued")
        assert [item.get("batch") for item in jobs] == ([True] if retained else [])
    if failed:
        if lane == "manual_queue":
            assert [item.get("resume") for item in jobs] == ["reserved"]
        if batch:
            assert other.get_setting(control.BATCH_REMAINING_KEY) == "2"
            assert control.startable_manual_run(PipelineDatabase(db.db_path))["batch"]
        assert not [f for f, t, _ in deferred if t is None and f.__name__ in ("production_run", "own_start")]
        assert len(problems) == 1 and "simulated" in problems[0][3]


@pytest.mark.parametrize("kind", ["daily", "second", "again", "resume", "version", "manual", "preview"])
def test_the_registered_job_and_its_real_run_claim_share_one_receipt(daemon_env, db, monkeypatch, kind):
    import json

    from src import autopilot, cadence, config, env_sync, stock, today

    run = "Morning"
    coord = main.PipelineCoordinator()
    coord.db = db
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "ping_healthcheck", lambda: None)
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a: [])
    monkeypatch.setattr(env_sync, "sync_on_start", lambda: "")
    monkeypatch.setattr(stock, "full", lambda *a: False)
    monkeypatch.setattr(cadence, "claim", lambda *a, **kw: None)
    monkeypatch.setattr(today, "waiting", lambda *a: None)
    attempts = []

    def worker(fmt, **kwargs):
        if (dispatch := kwargs.pop("dispatch", None)) and dispatch(lambda: True) is None:
            return {"status": "deferred"}
        attempt = kwargs.get("attempt", "")
        attempts.append(attempt)
        # The daemon launches subprocesses in production. Here the worker claims the same isolated database.
        monkeypatch.setattr(config, "WORKER_ATTEMPT_ID", attempt or "external")
        if kind == "resume":
            assert kwargs["resume"] == run
        else:
            db.create_run(run, "01_topic")
        main.claim_run(db, run)
        return {"status": "simulated", "run_id": run}

    monkeypatch.setattr(main, "run_in_worker", worker)
    options = ["--dry-run"] if kind == "preview" else []
    assert main.main(["daemon", "--time", "07:00", *options]) == 0
    daily = next(f for f, t, _ in FakeScheduler.instances[-1].jobs
                 if t not in ("interval", None) and getattr(f, "__name__", "") == "production_run")
    if kind == "resume":
        db.create_run(run, "01_topic")
    if kind in ("again", "resume", "version"):
        daily(own={"what": kind, "resume": run, "topic": "01_topic", "version": "earlier"})
    elif kind == "second":
        daily(second={"topic": "01_topic"})
    else:
        daily(manual=kind == "manual")
    assert len(attempts) == 1
    starts = json.loads(db.get_setting(autopilot.LOG) or "{}").get("starts", [])
    if kind == "manual":
        assert attempts == [""] and not starts
    elif kind == "preview":
        from datetime import UTC, datetime
        assert attempts[0] and not starts
        db.update_run(run, "failed")
        now = datetime.now(UTC)
        assert autopilot.latest_run(db, now, previews=True)["run_id"] == run
        assert not autopilot.latest_run(db, now)
        assert db.run_name(run) in today.video(db, now.timestamp()).line
    else:
        assert attempts[0] and len(starts) == 1
        assert (starts[0]["what"], starts[0]["run"], starts[0]["attempt"]) == (kind, run, attempts[0])


def test_daemon_runs_production_in_a_worker_process(daemon_env, monkeypatch):
    # 2026-10-23: a native crash in a run would have taken the daemon (its bot and schedule) down with it.
    calls, notes, cleared = _daemon_run(monkeypatch, daemon_env, {"status": "simulated", "run_id": "r1"})
    assert callable(calls[0][1].pop("dispatch"))
    assert calls[0][1].pop("attempt")
    assert calls == [("dual", {"dry_run": True, "schedule_posts": main.POST_SCHEDULING, "extra": ["--scheduled"],
                              "resume": None})]   # rc92: the worker knows it is the daily run
    assert notes == ["ping"] and not cleared


def test_a_crashed_worker_is_reported_and_its_run_cleared(daemon_env, monkeypatch):
    calls, notes, cleared = _daemon_run(monkeypatch, daemon_env, {"status": "crashed", "exit_code": 3221225477})
    assert cleared  # the orphaned run is failed and its topic requeued at once, not at the next restart
    assert any("crashed" in n and "0xC0000005" in n for n in notes)
    assert "ping" not in notes


def test_an_empty_queue_from_the_worker_is_reported(daemon_env, monkeypatch):
    detail = ("No topic is queued: 3 set aside by an earlier run (failed, cancelled or rejected) can be restored "
              "from Queue.")
    _, notes, _ = _daemon_run(monkeypatch, daemon_env, {"status": "queue_empty", "detail": detail})
    # QF-194: the selector's own reason, never "every topic has been published"
    assert notes[0] == "ping" and "No topic is ready" in notes[1] and "set aside" in notes[1]
    assert "published" not in notes[1]


def test_run_in_worker_passes_the_run_settings_and_reads_its_result(monkeypatch):
    import json
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        path = cmd[cmd.index("--result-file") + 1]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"status": "simulated", "run_id": "r9"}, f)
        return SimpleNamespace(returncode=0, communicate=lambda **kw: (None, ""))
    monkeypatch.setattr(main.subprocess, "Popen", fake_run)
    result = main.run_in_worker("reel", dry_run=True, schedule_posts=False)
    assert result == {"status": "simulated", "run_id": "r9", "exit_code": 0}
    cmd = seen["cmd"]
    assert cmd[2:4] == ["main.py", "run"] and "--background-polling" in cmd and "--require-live" in cmd
    assert "--dry-run" in cmd and "--schedule-posts" not in cmd
    assert not __import__("os").path.exists(cmd[cmd.index("--result-file") + 1])  # cleaned up


def test_run_in_worker_reports_a_crash_when_no_result_was_written(monkeypatch):
    monkeypatch.setattr(main.subprocess, "Popen", lambda cmd, **kw: SimpleNamespace(
        returncode=3221225477, communicate=lambda **kw: (None, "loading model\nWindows fatal exception: access violation\n")))
    result = main.run_in_worker("reel", dry_run=False, schedule_posts=True)
    assert result["status"] == "crashed" and result["exit_code"] == 3221225477
    assert "access violation" in result["stderr_tail"]


@pytest.mark.parametrize("outcome, expected", [
    ("simulated", {"status": "simulated", "run_id": "r1"}),
    ("empty", {"status": "queue_empty"}),
    ("boom", {"status": "failed"}),
])
def test_the_run_command_writes_its_outcome_for_the_daemon(monkeypatch, tmp_path, outcome, expected):
    import json

    class FakeCoordinator:
        def __init__(self, **kw):
            self.telegram_bot = SimpleNamespace()

        def run_cycle(self, *a, **k):
            if outcome == "empty":
                raise main.QueueEmpty("nothing left")
            if outcome == "boom":
                raise RuntimeError("stage failed")
            return {"status": "simulated", "run_id": "r1", "master_video": "m.mp4"}
    monkeypatch.setattr(main, "PipelineCoordinator", FakeCoordinator)
    out = tmp_path / "result.json"
    main.main(["run", "--dry-run", "--result-file", str(out)])
    written = json.loads(out.read_text(encoding="utf-8"))
    assert {k: written[k] for k in expected} == expected


def test_the_daemon_reports_a_refused_release_without_restarting(daemon_env, monkeypatch):
    # A release refused before the stop window causes no restart, so startup alone would never say so.
    reported = []
    monkeypatch.setattr(main, "announce_release", lambda db, bot: reported.append(db))
    main.main(["daemon", "--time", "07:00", "--dry-run"])
    poll = [f for f, t, k in FakeScheduler.instances[-1].jobs if t == "interval" and k.get("minutes") == 5]
    assert len(poll) == 1
    before = len(reported)
    poll[0]()
    assert len(reported) == before + 1


def test_bot_mode_owns_polling_so_its_review_waits_read_the_database(daemon_env, monkeypatch):
    # A Resend in the dev bot started a review wait that polled getUpdates beside the bot's own loop:
    # Telegram answered 409 Conflict every few seconds for as long as the review was open.
    seen = {}
    monkeypatch.setattr(main, "POST_SCHEDULING", False)
    coordinator = main.PipelineCoordinator()
    coordinator.telegram_bot.is_configured = lambda: True

    def stop(handler):
        seen["background_polling"] = getattr(coordinator.telegram_bot, "background_polling", False)
        raise KeyboardInterrupt
    coordinator.telegram_bot.poll_once = stop
    monkeypatch.setattr(main, "make_command_handler", lambda *a, **k: _stand_in_handler())
    monkeypatch.setattr(main, "PipelineDatabase", lambda: SimpleNamespace())
    assert main.main(["bot"]) == 0
    assert seen["background_polling"] is True


def _awaiting_review(db, run_id="run_r", decision=None):
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    db.update_run(run_id, "pending_approval")
    db.record_approval(run_id, db.list_all_topics()[0]["id"], 700)
    if decision:
        db.update_approval_decision(run_id, decision, decided_by="test")


def test_startup_resumes_every_review_still_awaiting_its_decision(db):
    # A restart ended the review's wait; a Regenerate tapped afterwards was recorded and never acted on.
    _awaiting_review(db, "run_a")
    _awaiting_review(db, "run_b", decision="regenerate")
    db.create_run("run_c", db.list_all_topics()[0]["id"])   # producing: not a review
    followed = []
    main.resume_reviews(SimpleNamespace(db=db), lambda run_id, resend: followed.append((run_id, resend)))
    assert sorted(followed) == [("run_a", False), ("run_b", False)]   # waits resume; cards are not re-sent


def test_a_resumed_review_acts_on_a_decision_made_while_nothing_waited(db):
    _awaiting_review(db, decision="regenerate")
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db = db
    coordinator.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    sent = []
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="", chat_id="", approver_ids=set())
    bot.send_approval_request = lambda *a, **k: sent.append(1)
    coordinator.telegram_bot = bot
    result = coordinator.request_approval("run_r", resend=False)
    assert result["decision"] == "regenerate" and result["topic_id"] == db.list_all_topics()[0]["id"]
    assert sent == []   # the card already in the chat is the one tapped


def test_a_regenerate_in_bot_mode_launches_the_regeneration_run(daemon_env, monkeypatch):
    launched = []
    trigger, _ = _bot_mode(monkeypatch, daemon_env, False)
    monkeypatch.setattr(main.subprocess, "Popen", lambda cmd, **k: launched.append(cmd) or SimpleNamespace(
        pid=1, poll=lambda: None, communicate=lambda **kw: ("", ""), returncode=0))
    assert trigger() and "--regenerate-from" not in launched[-1]


def test_the_run_command_regenerates_with_the_earlier_runs_feedback(monkeypatch):
    seen = {}

    class FakeCoordinator:
        def __init__(self, **kw):
            self.telegram_bot = SimpleNamespace()
            self.db = SimpleNamespace(get_setting=lambda key: None)

        def _await_reason(self, run_id, wait_seconds=120):
            seen["from"] = run_id
            return {"reason": "sound"}

        def run_cycle(self, topic_id, auto_approve, dry_run, require_live=False, content_format="reel", _regenerations=0, run_id=None,
                      named=False, offered=False):
            seen.update(topic=topic_id, regenerations=_regenerations, feedback=self._operator_feedback)
            return {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", FakeCoordinator)
    main.main(["run", "--dry-run", "--topic-id", "amber_room_heist", "--regenerate-from", "run_old"])
    assert seen == {"from": "run_old", "topic": "amber_room_heist", "regenerations": 1, "feedback": {"reason": "sound"}}


def test_your_reason_and_words_reach_the_steps_of_the_new_version(db, monkeypatch, tmp_path):
    """The same with the real coordinator: the reason and note on record are what its steps read (_feedback), and the
    worker's call is one the real run_cycle takes (a stand-in that did not know a new option hid the call's refusal)."""
    import inspect

    from src import improve
    real, made, seen = main.PipelineCoordinator, inspect.signature(main.PipelineCoordinator.run_cycle), {}
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_old", topic)
    db.update_run("run_old", "rejected", script_payload={"title": "T", "topic_id": topic})
    improve.record_reason(db, "run_old", "sound", "regenerate", "Too loud under the voice")

    def run_cycle(self, *args, **kwargs):
        asked = made.bind(self, *args, **kwargs).arguments
        seen.update(self._feedback(), topic=asked["topic_id"], count=asked["_regenerations"], named=asked["named"])
        return {"status": "simulated"}
    monkeypatch.setattr(real, "run_cycle", run_cycle)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: real(db, **kw))
    assert main.main(["run", "--dry-run", "--regenerate-from", "run_old"]) == 0
    assert {k: seen[k] for k in ("reason", "text", "from_run", "topic", "count", "named")} == {
        "reason": "sound", "text": "Too loud under the voice", "from_run": "run_old", "topic": topic, "count": 1,
        "named": False}


def test_the_sweep_resumes_only_decided_reviews_nothing_waits_on(db):
    _awaiting_review(db, "run_open")                                   # undecided: its card waits for you
    _awaiting_review(db, "run_cli", decision="rejected")              # decided from the command line
    _awaiting_review(db, "run_mine", decision="approved")             # this process already waits on it
    _awaiting_review(db, "run_late", decision="timeout")              # timed out: Resend reopens it
    followed = []
    main.resume_reviews(SimpleNamespace(db=db), lambda run_id, resend: followed.append(run_id),
                        waiting={"run_mine"}, decided_only=True)
    assert followed == ["run_cli"]


def test_the_daemon_sweeps_decided_reviews_but_not_during_a_production_run(daemon_env, monkeypatch):
    swept = []
    monkeypatch.setattr(main, "resume_reviews", lambda coordinator, follow, waiting=None, decided_only=False: swept.append(decided_only) or [])
    main.main(["daemon", "--time", "07:00", "--dry-run"])
    sweep = [f for f, t, k in FakeScheduler.instances[-1].jobs
             if t == "interval" and k.get("minutes") == 2 and f.__name__ == "sweep_reviews"]
    assert len(sweep) == 1
    swept.clear()
    sweep[0]()
    assert swept == [True]


def test_both_decision_paths_settle_a_timeout_the_same_way(db):
    # One failed the topic, the other left it in production, and one alerted a second time.
    _awaiting_review(db, decision="timeout")
    statuses, alerts = [], []
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    c.topic_engine = SimpleNamespace(record_status=lambda tid, status, run_id=None: statuses.append(status))
    c._alert = lambda *a, **k: alerts.append(a)
    c._settle_decision("run_r", db.list_all_topics()[0]["id"], "timeout")
    assert db.get_run("run_r")["status"] == "pending_approval" and statuses == [] and alerts == []
    assert db.get_topic_by_id(db.list_all_topics()[0]["id"])["status"] == "queued"


def test_the_regeneration_limit_holds_across_restarts(db, monkeypatch):
    # A regeneration started by a resumed wait always counted as the first, so the limit never applied.
    notes, made = [], []

    class FakeCoordinator:
        def __init__(self, **kw):
            self.db = db
            self.telegram_bot = SimpleNamespace(notify=lambda text, *a, **k: notes.append(text))

        def _await_reason(self, run_id, wait_seconds=120):
            return {}

        def run_cycle(self, *a, **k):
            made.append(k.get("_regenerations"))
            return {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", FakeCoordinator)
    db.create_run("run_second", db.list_all_topics()[0]["id"])
    db.set_setting("regenerations:run_second", str(main.MAX_REGENERATIONS))
    assert main.main(["run", "--dry-run", "--topic-id", "t", "--regenerate-from", "run_second"]) == 0
    assert made == [] and "limit reached" in notes[0]
    db.set_setting("regenerations:run_second", "1")
    main.main(["run", "--dry-run", "--topic-id", "t", "--regenerate-from", "run_second"])
    assert made == [2]


def test_a_bare_issue_survives_a_restart(db):
    # /issue without text waits for the next message; that wait lived only in memory.
    import time as clock
    from src.telegram_bot import TelegramApprovalBot
    first = TelegramApprovalBot(db=db, bot_token="", chat_id="", approver_ids=set())
    first._awaiting = ("issue", clock.time() + 600)
    restarted = TelegramApprovalBot(db=db, bot_token="", chat_id="", approver_ids=set())
    assert restarted._awaiting[0] == "issue"
    restarted._awaiting = None
    assert TelegramApprovalBot(db=db, bot_token="", chat_id="", approver_ids=set())._awaiting is None


@pytest.mark.parametrize("status, code", [("rejected", 0), ("regenerate", 0), ("scheduled", 0), ("timeout", 0),
                                          ("simulated", 0), ("failed", 1)])
def test_a_decided_run_is_not_reported_as_a_failed_worker(monkeypatch, status, code):
    # A Reject made bot mode log "Production worker failed with code 1".
    class FakeCoordinator:
        def __init__(self, **kw):
            self.telegram_bot = SimpleNamespace()

        def run_cycle(self, *a, **k):
            return {"status": status}
    monkeypatch.setattr(main, "PipelineCoordinator", FakeCoordinator)
    assert main.main(["run", "--dry-run"]) == code


def test_the_daemon_rechecks_unconfirmed_youtube_shorts(daemon_env, monkeypatch):
    # Stability row D: a Short of unknown outcome is asked again on a cadence (status only, never an upload)
    main.main(["daemon", "--time", "07:00"])
    jobs = [(f, t, k) for f, t, k in FakeScheduler.instances[-1].jobs if getattr(f, "__name__", "") == "recheck_shorts"]
    assert len(jobs) == 1
    _, trigger, kwargs = jobs[0]
    assert trigger == "interval" and kwargs.get("minutes") == main.SHORT_RECHECK_MINUTES
    assert kwargs.get("max_instances") == 1 and kwargs.get("coalesce") is True
    jobs[0][0]()   # a coordinator that cannot re-check: logged, never raised into the scheduler
