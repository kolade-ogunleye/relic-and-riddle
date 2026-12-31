"""U-26 (rc-regenqueue, dev 2026-12-08): a Regenerate decided on a resumed review while another run's worker held the
run slot was refused ("A production run is already in progress"), nothing started, the run was offered in no list
(only the newest run could be made again) and its topic stayed "in_production". A Regenerate or Make again chosen
while the slot is held now waits in the persisted queue, is shown with Cancel, and starts when the slot frees."""
import json
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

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
        captured.update(trigger=trigger_run, actions=kwargs.get("run_actions"), produce=kwargs.get("produce_batch"))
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
    monkeypatch.setattr(main, "start_post_ticker", lambda coord, bot, stop=None: None)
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
    assert item["body"] == "Starts after the current run."
    assert item["actions"][0] == {"text": "⏹ Cancel", "callback_data": f"unqueue:{db.run_key('run_53')}"}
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
    bot.produce(2)                                                      # a /produce batch's episode is being made
    _sent_back(db, tmp_path, "run_53", topic)
    reply = bot.actions["rerender"]("run_53")
    assert reply.done is True and "New version queued" in reply and "Not done" not in reply
    again = bot.actions["rerender"]("run_53")                           # a second tap never queues it twice
    assert "Already queued" in again and control.queued_run_ids(db) == ["run_53"]
    _end_worker(bot, bot.procs[0])                                      # the batch's episode ends cleanly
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


@pytest.mark.parametrize("event", ["pause", "making", "expired", "removed", "renewed", "lost", "ready", "manual"])
def test_a_bot_worker_prepared_before_a_queue_change_rechecks_at_launch(db, monkeypatch, event):
    from src.db import PipelineDatabase

    then = datetime.now(UTC)
    db.set_setting(control.BATCH_STARTED_KEY, then.isoformat())
    db.set_setting(control.BATCH_REMAINING_KEY, "0")
    entry = {"content_format": "reel", "batch": event != "manual"}
    control.queue_manual_run(db, entry)
    other = PipelineDatabase(db.db_path)
    prepared = []

    def prepare():
        prepared.append(True)
        if event == "expired":
            other.set_setting(control.BATCH_STARTED_KEY, (then - timedelta(hours=25)).isoformat())
        elif event in ("pause", "making", "manual"):
            other.set_setting(control.MAKING_PAUSED_KEY if event == "making" else control.PAUSED_KEY, "true")
        elif event in ("removed", "lost"):
            assert control.remove_manual_run(other, entry)
            if event == "lost":
                control.queue_manual_run(other, {"content_format": "reel", "resume": "other"})
        elif event == "renewed":
            other.set_setting(control.BATCH_STARTED_KEY, (then + timedelta(minutes=1)).isoformat())
        return {}

    monkeypatch.setattr(main.config, "worker_environment", prepare)
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    assert prepared == [True]
    assert len(bot.launched) == int(event in ("ready", "manual"))
    pending = json.loads(other.get_setting(control.MANUAL_QUEUE_KEY) or "[]")
    if event == "lost":
        assert [p.get("resume") for p in pending] == ["other"]
    else:
        assert [p.get("batch") for p in pending] == ([True] if event in ("pause", "making", "renewed") else [])


@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize("change", ["making", "full", "release", "replaced", "ready"])
def test_a_refused_first_standalone_episode_cannot_run_under_an_older_reservation(db, monkeypatch, old, change):
    from src.db import PipelineDatabase

    earlier = (datetime.now(UTC) - timedelta(hours=2)).isoformat() if old else ""
    db.set_setting(control.BATCH_STARTED_KEY, earlier)
    db.set_setting(control.BATCH_REMAINING_KEY, "0")
    other = PipelineDatabase(db.db_path)
    replacement = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    hold = []
    real = control.queue_wait_reason
    monkeypatch.setattr(control, "queue_wait_reason", lambda *a: "installing" if hold else real(*a))

    def prepare():
        if change in ("full", "making"):
            other.set_setting(control.PAUSED_KEY if change == "full" else control.MAKING_PAUSED_KEY, "true")
        if change == "replaced":
            other.set_setting(control.BATCH_STARTED_KEY, replacement)
            other.set_setting(control.BATCH_REMAINING_KEY, "4")
        if change == "release":
            hold.append(True)
        return {}

    monkeypatch.setattr(main.config, "worker_environment", prepare)
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    reply = bot.produce(3)
    if change == "ready":
        assert "Producing 3" in reply and len(bot.launched) == 1
        assert other.get_setting(control.BATCH_REMAINING_KEY) == "2"
        return
    assert reply.done is False and not bot.launched
    assert json.loads(other.get_setting(control.MANUAL_QUEUE_KEY) or "[]") == []
    assert other.get_setting(control.BATCH_STARTED_KEY) == (replacement if change == "replaced" else earlier)
    assert other.get_setting(control.BATCH_REMAINING_KEY) == ("4" if change == "replaced" else "0")
    hold.clear()
    other.set_setting(control.PAUSED_KEY, "")
    other.set_setting(control.MAKING_PAUSED_KEY, "")
    after = _bot(other, monkeypatch, {"decision": "pending"})
    assert not after.launched


def test_two_runs_that_need_make_again_are_both_offered(db, tmp_path):
    """Only the newest was offered: once #54's item replaced #53's, #53 was in no list."""
    first, second = db.list_all_topics()[0]["id"], db.list_all_topics()[1]["id"]
    _sent_back(db, tmp_path, "run_53", first)
    _sent_back(db, tmp_path, "run_54", second, status="rejected")
    with db._conn() as conn:   # sent back 10 minutes ago: past the start's grace (rc84 item 6), and never begun
        conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = 'run_53'",
                     ((datetime.now(UTC) - timedelta(minutes=10)).isoformat(),))
    items = {i["run"]: i for i in notice_conditions._late(db)}
    assert set(items) == {"run_53"} and items["run_53"]["actions"][0]["text"] == "Make again"
    # rc92: you rejected #54 yourself, so no message rings for it; its Make again stands in the lists
    assert {r["run_id"] for r in control.rerenderable_runs(db)} == {"run_53", "run_54"}
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", first, "--regenerate-from", "run_53"]})
    assert notice_conditions._late(db) == []                            # queued: its own item, not Make again
    assert [i["run"] for i in notice_conditions._queued(db)] == ["run_53"]


def _decided_at(db, run_id, topic_id, minutes_ago):
    db.record_approval(run_id, topic_id)
    when = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE approvals SET decision = 'regenerate', decision_timestamp = ? WHERE run_id = ?",
                     (when, run_id))


def test_no_topic_is_left_in_production_without_a_live_or_queued_run(db, tmp_path, monkeypatch):
    """A queued version holds its topic; Cancel releases it (Make again stays on the run); at startup a topic whose
    new version never started and does not wait is released (the lander requeued Nazca by hand)."""
    first, second = db.list_all_topics()[0]["id"], db.list_all_topics()[1]["id"]
    _sent_back(db, tmp_path, "run_53", first)
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", first, "--regenerate-from", "run_53"]})
    handle = make_command_handler(db, lambda: None, lambda **kw: "started")
    text, _ = handle("unqueue", db.run_key("run_53"))
    assert text.startswith("⏹ Not started: the queued new version") and control.queued_run_ids(db) == []
    again, _ = handle("unqueue", db.run_key("run_53"))                 # N1: a second Cancel on the same item
    assert again.endswith("is no longer queued; nothing was cancelled.") and "already started" not in again
    assert _topic_status(db, first) == "queued"
    assert [r["run_id"] for r in control.rerenderable_runs(db)] == ["run_53"]
    _sent_back(db, tmp_path, "run_77", second)                          # a Regenerate a restart left unstarted
    _decided_at(db, "run_77", second, minutes_ago=main.REGENERATE_RELEASE_SECONDS / 60 + 1)
    coordinator = SimpleNamespace(db=db, topic_engine=None, telegram_bot=SimpleNamespace(notify=lambda *a, **k: None))
    main._report_interrupted(coordinator, coordinator.telegram_bot)
    assert _topic_status(db, second) == "queued" and control.stale_topics(db) == {}


def test_the_release_waits_out_the_reason_window_and_never_touches_a_run_a_live_process_owns(db, tmp_path,
                                                                                               monkeypatch):
    """F3: a live worker's own Regenerate released its run and waits for the reason before its new run exists."""
    from src.telegram_bot import REGEN_DETAIL_SECONDS
    assert main.REGENERATE_RELEASE_SECONDS > 120 + REGEN_DETAIL_SECONDS + 60   # the reason window and a grace
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_77", topic)
    _decided_at(db, "run_77", topic, minutes_ago=3)                     # its worker may still be waiting for words
    assert main.release_unstarted_regenerations(db) == [] and _topic_status(db, topic) == "in_production"
    _decided_at(db, "run_77", topic, minutes_ago=main.REGENERATE_RELEASE_SECONDS / 60 + 1)
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda db_, run_id: 4242)   # a live process owns it
    assert main.release_unstarted_regenerations(db) == [] and _topic_status(db, topic) == "in_production"
    monkeypatch.setattr(main, "run_owned_elsewhere", lambda db_, run_id: None)
    assert main.release_unstarted_regenerations(db) == [topic] and _topic_status(db, topic) == "queued"


def test_cancel_after_the_queued_run_started_never_cancels_the_running_run(db, tmp_path):
    """F1: a stale Cancel on the queued item, tapped after its Re-render started, cancelled the live run unasked."""
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_60", topic)
    db.update_run("run_60", "producing")                                # its Re-render started before the tap
    handle = make_command_handler(db, lambda: None, lambda **kw: "started")
    text, buttons = handle("unqueue", db.run_key("run_60"))
    assert "already started" in text and "Cancel run" in text
    assert db.get_setting("cancel_run:run_60") in (None, "")            # nothing was cancelled
    assert buttons[0] == [{"text": "⏳ Progress", "callback_data": "cprog:"}]


def test_a_launch_that_fails_or_loses_the_slot_keeps_its_place_at_the_front(db, tmp_path, monkeypatch):
    """F5: the entry was taken off the queue before the launch; a failed launch lost it, a lost race sent it last."""
    first, second = db.list_all_topics()[0]["id"], db.list_all_topics()[1]["id"]
    _sent_back(db, tmp_path, "run_53", first)
    _sent_back(db, tmp_path, "run_54", second)
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    bot.trigger()
    bot.actions["rerender"]("run_53")
    bot.actions["rerender"]("run_54")
    monkeypatch.setattr(main.config, "worker_environment", lambda: (_ for _ in ()).throw(OSError("no env")))
    _end_worker(bot, bot.procs[0])                                      # the launch raises
    assert control.queued_run_ids(db) == ["run_53", "run_54"] and len(bot.launched) == 1
    monkeypatch.undo()
    bot = _bot(db, monkeypatch, {"decision": "pending"})                # starts again: the head starts first
    assert "run_53" in bot.launched[0] and control.queued_run_ids(db) == ["run_54"]
    bot.timers.clear()
    bot.trigger()                                                       # someone else's Render took the slot
    assert len(bot.launched) == 1                                       # refused: the head is still waiting
    assert control.queued_run_ids(db) == ["run_54"]


def test_paused_or_installing_the_queue_waits_and_its_item_says_why(db, tmp_path, monkeypatch):
    """F8: the queue started a paid run while paused, and inside a release install."""
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_53", topic)
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", topic, "--regenerate-from", "run_53"]})
    db.set_setting(control.PAUSED_KEY, "true")
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    # Item 6 (2026-12-09): the operator's own new version starts while paused, as /render does; pause holds a
    # batch's next episode (test_b1209_l3_batch_slot)
    assert len(bot.launched) == 1 and control.queued_run_ids(db) == []
    db.set_setting(control.PAUSED_KEY, "false")
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--topic-id", topic, "--regenerate-from", "run_53"]})
    receipt = tmp_path / "control" / "release.json"
    receipt.parent.mkdir()
    receipt.write_text("{}", encoding="utf-8")
    (receipt.parent / "Pipeline.hold").write_text("v1", encoding="utf-8")
    monkeypatch.setenv("RELIC_RELEASE_RECEIPT", str(receipt))
    assert notice_conditions._queued(db)[0]["body"].endswith("Waiting: an update is being installed.")
    monkeypatch.undo()
    monkeypatch.setenv("RELIC_RELEASE_RECEIPT", str(receipt))
    (receipt.parent / "Pipeline.hold").unlink()                         # installed: the 3-minute check after it
    slow = (datetime.now(UTC) - timedelta(minutes=6)).isoformat()   # a slow restart: still inside the check
    receipt.write_text(json.dumps({"outcome": "deployed", "at": slow}), encoding="utf-8")
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    assert bot.launched == [] and control.queue_wait_reason(db) == "an update is being installed"
    earlier = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    receipt.write_text(json.dumps({"outcome": "deployed", "at": earlier}), encoding="utf-8")
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    assert len(bot.launched) == 1 and control.queued_run_ids(db) == []


def test_the_queued_wording_counts_what_you_can_see_and_names_a_review_the_slot_waits_on(db, tmp_path):
    """F4: the reply counted batch episodes you cannot see, and the item and the reply said it differently."""
    first, second, third = (t["id"] for t in db.list_all_topics())
    for run_id, topic in (("run_53", first), ("run_54", second)):
        _sent_back(db, tmp_path, run_id, topic)
    main.queue_manual_run(db, {"content_format": "reel"})               # a batch episode, not shown
    for run_id, topic in (("run_53", first), ("run_54", second)):
        main.queue_manual_run(db, {"content_format": "reel",
                                   "extra": ["--topic-id", topic, "--regenerate-from", run_id]})
    bodies = [i["body"] for i in notice_conditions._queued(db)]
    assert bodies == ["Starts after the current run.", "Starts after the current run and 1 queued."]
    assert html_free(main.queued_reply(db, "run_54")).endswith("Starts after the current run and 1 queued.")
    db.create_run("run_90", third)                                      # the slot's worker waits on its review
    db.update_run("run_90", "pending_approval")
    db.record_approval("run_90", third)
    db.set_setting("run_owner:run_90", '{"pid": 1}')
    assert control.queued_wait_text(db, "run_53") == f"Starts after the review of {db.run_label('run_90')}."


def html_free(text):
    import html
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", str(text)))


def _daemon(db, monkeypatch, during, topic, decision="regenerate", approval=None):
    """main.py daemon as it starts, offline: its jobs, what it said, its run actions and the daily job's handle."""
    import contextlib

    import apscheduler.schedulers.blocking as blocking
    jobs, said, captured, handles = [], [], {}, []

    class Scheduler:
        def __init__(self, *a, **k):
            pass

        def add_job(self, func, trigger=None, **kwargs):
            jobs.append((func, trigger, kwargs))
            handles.append((trigger, SimpleNamespace(next_run_time=None)))
            return handles[-1][1]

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
                                  request_approval=approval or (lambda run_id, **k: {"decision": decision,
                                                                                     "topic_id": topic}),
                                  rerender_refusal=lambda run_id: None,
                                  remake_args=lambda run_id: ["--regenerate-from", run_id, "--topic-id", "t"])

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, actions=kwargs.get("run_actions"))
        return _stand_in_handler()

    def run_in_worker(*a, **k):
        if (dispatch := k.pop("dispatch", None)) and dispatch(lambda: True) is None:
            return {"status": "deferred"}
        monkeypatch.setattr(main, "threading", fake_threading)
        result = during(captured) if during else None
        monkeypatch.setattr(main, "threading", threading)
        return result or {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "run_in_worker", run_in_worker)
    monkeypatch.setattr(main, "resume_reviews", lambda coord, follow, waits, **k: captured.setdefault("follow", follow))
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["daemon", "--time", "07:00", "--dry-run"]) == 0
    cron = next(h for t, h in handles if t is not None and t != "interval")
    production_run = next(f for f, t, k in jobs if getattr(f, "__name__", "") == "production_run")

    def started():
        return [k["kwargs"] for f, t, k in jobs if t is None and getattr(f, "__name__", "") == "production_run"]
    return SimpleNamespace(jobs=jobs, said=said, cron=cron, run=production_run, started=started)


def test_daemon_a_resumed_regenerate_and_a_make_again_while_a_run_holds_the_lock_are_queued_and_said(db, tmp_path,
                                                                                                    monkeypatch):
    """The daemon's resumed review queued its regeneration silently, and its Make again was refused while busy."""
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_53", topic)
    _sent_back(db, tmp_path, "run_60", db.list_all_topics()[2]["id"], status="rejected")
    seen = {}

    def during(captured):   # while this run holds the lock: the resumed decision, then Make again on another
        if seen:
            return None   # the queued regeneration's own run
        captured["follow"]("run_53", resend=False)
        captured["threads"][-1].target()
        seen["make_again"] = captured["actions"]["rerender"]("run_60")
    d = _daemon(db, monkeypatch, during, topic)
    d.run(manual=True)                                                  # holds the lock; ends; the queue drains
    assert any("New version queued" in s for s in d.said)               # said, not silently queued
    assert seen["make_again"].done is True and "New version queued" in seen["make_again"]
    (job,) = d.started()
    assert job["extra"][-1] == "run_53" and job["queued"] is True       # the first queued starts when the lock frees
    assert control.queued_run_ids(db) == ["run_53", "run_60"]           # taken off only once it runs (F5)
    d.run(**job)
    assert control.queued_run_ids(db) == ["run_60"]                     # the next waits for that one


def test_daemon_a_hand_off_keeps_the_slot_for_the_daily_run_and_the_queued_run_starts_after_it(db, tmp_path,
                                                                                                 monkeypatch):
    """F2: the queued run took the slot the hand-off freed, and the daily run was skipped."""
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_60", topic, status="rejected")
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--regenerate-from", "run_60", "--topic-id", topic]})
    order = []

    def during(captured):   # the first run hands its review off; the others end as usual
        order.append("run")
        return {"status": "pending_approval", "handed_off": True, "run_id": "run_x"} if len(order) == 1 else None
    d = _daemon(db, monkeypatch, during, topic, decision="pending")   # the handed-off review stays undecided
    d.jobs.clear()
    d.cron.next_run_time = datetime.now(UTC) + timedelta(minutes=10)
    d.run(manual=True)                                                  # a worker hands its review off and ends
    assert d.started() == []                                            # the slot is kept for the daily run
    d.run(content_format="dual")                                        # a run ending inside the window: no drain
    assert d.started() == []
    d.cron.next_run_time = datetime.now(UTC) + timedelta(days=1)        # the daily run has fired
    d.run(content_format="dual")
    (job,) = d.started()
    assert job["extra"][1] == "run_60"                                  # the queued run starts after it


def test_daemon_the_queued_run_starts_before_the_batchs_next_episode(db, tmp_path, monkeypatch):
    """F5: continue_batch scheduled its episode beside the drained run; which took the lock was up to the scheduler."""
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_60", topic, status="rejected")
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--regenerate-from", "run_60", "--topic-id", topic]})
    db.set_setting("produce_remaining", "1")
    db.set_setting("produce_started_at", datetime.now(UTC).isoformat())
    d = _daemon(db, monkeypatch, None, topic)
    d.jobs.clear()
    d.run(manual=True, batch=True)                                      # a batch episode ends cleanly
    (job,) = d.started()
    assert job["extra"][1] == "run_60"                                  # one start: the queued version
    d.jobs.clear()
    d.run(**job)
    (job,) = d.started()
    assert job["extra"] is None and job["queued"] is True and job["batch"] is True   # then the batch's next one


def _join_review_waits():
    for t in [t for t in threading.enumerate() if t.name == "review-wait"]:
        t.join(10)


def test_daemon_a_late_decision_on_a_handed_off_review_never_starts_the_queue_ahead_of_the_daily_run(db, tmp_path,
                                                                                                     monkeypatch):
    """The intermittent hand-off failure: the handed-off review's wait drained the queue from its own thread when it
    ended; decided late (after the daily run had fired, before it took the lock), that drain scheduled the queued run
    ahead of the daily run and beside the daily run's own drain (two starts scheduled; 2 of 60 loop runs)."""
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_60", topic, status="rejected")
    main.queue_manual_run(db, {"content_format": "reel", "extra": ["--regenerate-from", "run_60", "--topic-id", topic]})
    gate, calls = threading.Event(), []

    def during(captured):
        calls.append(captured)
        return {"status": "pending_approval", "handed_off": True, "run_id": "run_x"} if len(calls) == 1 else None
    d = _daemon(db, monkeypatch, during, topic, approval=lambda run_id, **k: gate.wait(10) and {"decision": "rejected",
                                                                                               "status": "rejected"})
    d.jobs.clear()
    d.cron.next_run_time = datetime.now(UTC) + timedelta(minutes=10)
    d.run(manual=True)                                                  # hands off; its wait blocks on the decision
    d.cron.next_run_time = datetime.now(UTC) + timedelta(days=1)        # the daily run has fired
    gate.set()                                                          # decided now, before it takes the lock
    _join_review_waits()
    assert d.started() == []                                            # nothing scheduled ahead of the daily run
    d.run(content_format="dual")
    (job,) = d.started()                                                # one start, after the daily run
    assert job["extra"][1] == "run_60"


def test_bot_two_drains_at_once_launch_the_queued_run_once(db, tmp_path, monkeypatch):
    """The drain's 5 s timer and its 2-minute sweep at the same moment, with a slow process start: both saw a free
    slot and launched the same queued run twice."""
    import time
    topic = db.list_all_topics()[0]["id"]
    _sent_back(db, tmp_path, "run_53", topic)
    bot = _bot(db, monkeypatch, {"decision": "pending"})
    bot.trigger()
    bot.actions["rerender"]("run_53")
    fake_popen = main.subprocess.Popen

    def slow(cmd, **k):
        time.sleep(0.3)
        return fake_popen(cmd, **k)
    monkeypatch.setattr(main.subprocess, "Popen", slow)
    bot.procs[0].returncode = 0
    monitor = next(t for t in bot.threads if t.name == "worker-monitor")
    monitor.target(*monitor.args)
    (drain,) = bot.timers
    both = [threading.Thread(target=drain) for _ in range(2)]
    [t.start() for t in both]
    [t.join(10) for t in both]
    assert len(bot.launched) == 2 and control.queued_run_ids(db) == []   # #54's worker, then run_53's once
