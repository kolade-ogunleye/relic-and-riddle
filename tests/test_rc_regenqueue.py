"""U-26 (rc-regenqueue, dev 2026-12-08): a Regenerate decided on a resumed review while another run's worker held the
run slot was refused ("A production run is already in progress"), nothing started, the run was offered in no list
(only the newest run could be made again) and its topic stayed "in_production". A Regenerate or Make again chosen
while the slot is held now waits in the persisted queue, is shown with Cancel, and starts when the slot frees."""
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import main
from src import control, notice_conditions
from src.control import make_command_handler


def _stand_in_handler():
    def handler(command, args):
        return ""
    handler.resume_kept_undos = lambda: 0
    return handler


def _sent_back(db, tmp_path, run_id, topic_id, status="regenerate"):
    """A rendered run sent back with Regenerate (its topic still in production), as #53 was."""
    db.create_run(run_id, topic_id)
    db.update_run(run_id, status, master_video_path=str(tmp_path / f"{run_id}.mp4"))
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'in_production' WHERE id = ?", (topic_id,))


def _topic_status(db, topic_id):
    return next(t["status"] for t in db.list_all_topics() if t["id"] == topic_id)


def _bot(db, monkeypatch, decision):
    """main.py bot up to its first poll, offline: its threads and timers are recorded, not started, and every worker
    launch is recorded with a process the test ends (proc.returncode)."""
    threads, timers, launched, procs, captured = [], [], [], [], {}

    class FakeThread:
        def __init__(self, *a, target=None, args=(), name=None, daemon=None, **k):
            self.target, self.args, self.name = target, args, name

        def start(self):
            threads.append(self)

    def fake_timer(seconds, function, *a, **k):
        return SimpleNamespace(start=lambda: timers.append(function))
    fake_threading = SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    fake_threading.Thread, fake_threading.Timer = FakeThread, fake_timer
    monkeypatch.setattr(main, "threading", fake_threading)

    real_popen = main.subprocess.Popen

    def popen(cmd, **k):
        if "main.py" not in cmd:   # git, for the suite's tracked-writes guard
            return real_popen(cmd, **k)
        proc = SimpleNamespace(pid=22512 + len(procs), returncode=None)
        proc.poll = lambda: proc.returncode
        launched.append(cmd)
        procs.append(proc)
        return proc

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, actions=kwargs.get("run_actions"))
        return _stand_in_handler()

    def stop(handler):
        raise KeyboardInterrupt
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: True, poll_once=stop,
                          notify=lambda text, *a, **k: captured.setdefault("said", []).append(str(text)),
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = SimpleNamespace(telegram_bot=bot, db=db, topic_engine=None,
                                  audio_engine=SimpleNamespace(voice_quota=lambda: None), post_due=lambda: None,
                                  confirm_posted=None, confirm_not_posted=None, simulate_publish=None,
                                  request_approval=lambda run_id, **k: dict(decision, run_id=run_id),
                                  rerender_refusal=lambda run_id: None,
                                  remake_args=lambda run_id: ["--regenerate-from", run_id, "--topic-id", "x"])
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "start_post_ticker", lambda coord, bot: None)
    monkeypatch.setattr(main, "resume_reviews", lambda coord, follow, waits, **k: captured.setdefault("follow", follow))
    monkeypatch.setattr(main.subprocess, "Popen", popen)
    monkeypatch.setattr(main.worker_deadline, "supervise", lambda proc, *a: ("", "", False))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a, **k: [])
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["bot"]) == 0
    return SimpleNamespace(threads=threads, timers=timers, launched=launched, procs=procs, **captured)


def _end_worker(bot, proc):
    """The worker exits and its monitor runs (the slot frees), then the timer it leaves behind."""
    proc.returncode = 0
    monitor = next(t for t in bot.threads if t.name == "worker-monitor" and t.args[0] is proc)
    monitor.target(*monitor.args)
    for start in list(bot.timers):
        bot.timers.remove(start)
        start()


def test_a_regenerate_decided_while_another_worker_holds_the_slot_is_queued_shown_and_started(db, tmp_path,
                                                                                             monkeypatch):
    """The resumed review of #53 decided Regenerate while #54's worker ran: it waits, its item says so, and it starts
    when that worker ends (it was refused and lost)."""
    nazca, richat = db.list_all_topics()[0]["id"], db.list_all_topics()[1]["id"]
    bot = _bot(db, monkeypatch, {"decision": "regenerate", "topic_id": nazca})
    bot.trigger()                                                       # #54's worker holds the slot
    assert len(bot.launched) == 1
    _sent_back(db, tmp_path, "run_53", nazca)
    bot.follow("run_53", resend=False)                                  # the resumed review's wait
    wait = next(t for t in bot.threads if t.name == "review-wait")
    wait.target()
    assert len(bot.launched) == 1                                       # not a second worker beside #54's
    assert control.queued_run_ids(db) == ["run_53"]
    assert any("New version queued" in s for s in bot.said)
    (item,) = notice_conditions._queued(db)
    assert item["title"] == "New version queued" and item["run"] == "run_53"
    assert item["body"] == "Starts when the current run finishes."
    assert item["actions"][0] == {"text": "⏹ Cancel", "callback_data": f"runstopok:{db.run_key('run_53')}"}
    assert [r["run_id"] for r in control.rerenderable_runs(db)] == []   # offered once, as queued
    assert control.stale_topics(db) == {}                               # its topic is held by the waiting version
    _sent_back(db, tmp_path, "run_richat", richat, status="rejected")   # #54 decided; its worker ends
    _end_worker(bot, bot.procs[0])
    assert len(bot.launched) == 2
    cmd = bot.launched[1]
    assert cmd[cmd.index("--regenerate-from") + 1] == "run_53" and cmd[cmd.index("--topic-id") + 1] == nazca
    assert control.queued_run_ids(db) == [] and notice_conditions._queued(db) == []


def test_make_again_while_busy_is_queued_once_and_a_batch_episode_waits_behind_it(db, tmp_path, monkeypatch):
    topic = db.list_all_topics()[0]["id"]
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    bot.trigger()
    _sent_back(db, tmp_path, "run_53", topic)
    reply = bot.actions["rerender"]("run_53")
    assert reply.done is True and "New version queued" in reply and "Not done" not in reply
    again = bot.actions["rerender"]("run_53")                           # a second tap never queues it twice
    assert "Already queued" in again and control.queued_run_ids(db) == ["run_53"]
    db.set_setting("produce_remaining", "1")                            # a /produce batch's episode ends cleanly
    db.set_setting("produce_started_at", datetime.now(UTC).isoformat())
    _end_worker(bot, bot.procs[0])
    assert "--regenerate-from" in bot.launched[1]                       # the queued version first
    _end_worker(bot, bot.procs[1])
    assert "--regenerate-from" not in bot.launched[2] and len(bot.launched) == 3   # then the batch's next episode


def test_a_queue_left_by_a_restart_starts_when_the_bot_starts_again(db, tmp_path, monkeypatch):
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_53", topic)
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", topic, "--regenerate-from", "run_53"]})
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    (cmd,) = bot.launched
    assert cmd[cmd.index("--regenerate-from") + 1] == "run_53" and control.queued_run_ids(db) == []


def test_two_runs_that_need_make_again_are_both_offered(db, tmp_path):
    """Only the newest was offered: once #54's item replaced #53's, #53 was in no list."""
    first, second = db.list_all_topics()[0]["id"], db.list_all_topics()[1]["id"]
    _sent_back(db, tmp_path, "run_53", first)
    _sent_back(db, tmp_path, "run_54", second, status="rejected")
    items = {i["run"]: i for i in notice_conditions._late(db)}
    assert set(items) == {"run_53", "run_54"}
    assert [items[r]["actions"][0]["text"] for r in ("run_53", "run_54")] == ["Make again", "Make again"]
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", first, "--regenerate-from", "run_53"]})
    assert [i["run"] for i in notice_conditions._late(db)] == ["run_54"]   # queued: its own item, not Make again
    assert [i["run"] for i in notice_conditions._queued(db)] == ["run_53"]


def test_no_topic_is_left_in_production_without_a_live_or_queued_run(db, tmp_path, monkeypatch):
    """A queued version holds its topic; Cancel releases it (Make again stays on the run); at startup a topic whose
    new version never started and does not wait is released (the lander requeued Nazca by hand)."""
    first, second = db.list_all_topics()[0]["id"], db.list_all_topics()[1]["id"]
    _sent_back(db, tmp_path, "run_53", first)
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", first, "--regenerate-from", "run_53"]})
    handle = make_command_handler(db, lambda: None, lambda **kw: "started")
    reply = handle("runstopok", db.run_key("run_53"))
    text = reply[0] if isinstance(reply, tuple) else reply
    assert "cancelled" in text and control.queued_run_ids(db) == []
    assert _topic_status(db, first) == "queued"
    assert [r["run_id"] for r in control.rerenderable_runs(db)] == ["run_53"]
    _sent_back(db, tmp_path, "run_77", second)                          # a Regenerate a restart left unstarted
    coordinator = SimpleNamespace(db=db, topic_engine=None, telegram_bot=SimpleNamespace(notify=lambda *a, **k: None))
    main._report_interrupted(coordinator, coordinator.telegram_bot)
    assert _topic_status(db, second) == "queued" and control.stale_topics(db) == {}


def test_daemon_a_resumed_regenerate_and_a_make_again_while_a_run_holds_the_lock_are_queued_and_said(db, tmp_path,
                                                                                                    monkeypatch):
    """The daemon's resumed review queued its regeneration silently, and its Make again was refused while busy."""
    import contextlib

    import apscheduler.schedulers.blocking as blocking
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_53", topic)
    _sent_back(db, tmp_path, "run_60", db.list_all_topics()[2]["id"], status="rejected")
    jobs, said, captured, seen = [], [], {}, {}

    class Scheduler:
        def __init__(self, *a, **k):
            pass

        def add_job(self, func, trigger=None, **kwargs):
            jobs.append((func, trigger, kwargs))
            return SimpleNamespace(next_run_time=None)

        def start(self):
            raise KeyboardInterrupt

    class FakeThread:   # the review wait runs where the test says
        def __init__(self, *a, target=None, name=None, **k):
            self.target, self.name = target, name

        def start(self):
            captured.setdefault("threads", []).append(self)
    fake_threading = SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    fake_threading.Thread = FakeThread
    monkeypatch.setattr(blocking, "BlockingScheduler", Scheduler)
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False,
                          notify=lambda text, *a, **k: said.append(str(text)), show_dashboard=lambda *a, **k: None,
                          warm_up=lambda: None, _api=lambda *a, **k: {}, send_photo=None, send_audio=None,
                          delete_message=None, chat_id="1")
    coordinator = SimpleNamespace(telegram_bot=bot, db=db, topic_engine=None,
                                  audio_engine=SimpleNamespace(voice_quota=lambda: None), post_due=lambda: None,
                                  confirm_posted=None, confirm_not_posted=None, simulate_publish=None,
                                  request_approval=lambda run_id, **k: {"decision": "regenerate", "topic_id": topic},
                                  rerender_refusal=lambda run_id: None,
                                  remake_args=lambda run_id: ["--regenerate-from", run_id, "--topic-id", "t"])

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, actions=kwargs.get("run_actions"))
        return _stand_in_handler()

    def run_in_worker(*a, **k):   # while this run holds the lock: the resumed decision, then Make again on another
        monkeypatch.setattr(main, "threading", fake_threading)
        captured["follow"]("run_53", resend=False)
        captured["threads"][-1].target()
        seen["make_again"] = captured["actions"]["rerender"]("run_60")
        monkeypatch.setattr(main, "threading", threading)
        return {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "run_in_worker", run_in_worker)
    monkeypatch.setattr(main, "resume_reviews", lambda coord, follow, waits, **k: captured.setdefault("follow", follow))
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["daemon", "--time", "07:00", "--dry-run"]) == 0
    production_run = next(f for f, t, k in jobs if getattr(f, "__name__", "") == "production_run")
    production_run(manual=True)                                         # holds the lock; ends; the queue drains
    assert any("New version queued" in s for s in said)                 # said, not silently queued
    assert seen["make_again"].done is True and "New version queued" in seen["make_again"]
    started = [k["kwargs"] for f, t, k in jobs if t is None and getattr(f, "__name__", "") == "production_run"]
    assert started[0]["extra"][-1] == "run_53"                          # the first queued starts when the lock frees
    assert control.queued_run_ids(db) == ["run_60"]                     # the next waits for that one
