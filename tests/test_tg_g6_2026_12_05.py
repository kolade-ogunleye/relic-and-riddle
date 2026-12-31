"""TG group 6 (run control and queue, release gate rows QF-173, QF-174, QF-176, QF-193): each row through the real
dispatch (typed messages through `_process_update`, the command handler as the bot builds it, both launchers as
main.py builds them), asserting what is persisted (database rows, settings, report files) and what is launched."""
import json
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

import main
from src import config, control
from src.control import make_command_handler
from tests.test_ui01e_review_panel import make_bot


# ------------------------------------------------------------------------------------------------ the typed path
@pytest.fixture
def typed(db, monkeypatch):
    """A typed message through the bot's `_process_update`: returns every reply the chat would get for it."""
    bot, _ = make_bot(db, monkeypatch)
    replies = []
    bot.start_operator_job = lambda title, work, **kw: replies.append(work())
    bot.notify = lambda text, *a, **kw: replies.append(text)
    bot.show_dashboard = lambda text=None, *a, **kw: replies.append(text) or True
    bot._typed_panel = lambda screen=None: None
    handlers = {"h": make_command_handler(db, lambda: None, lambda **kw: "started")}

    def send(text, handler=None):
        replies.clear()
        msg = {"message_id": 900 + len(text), "from": {"id": 7}, "chat": {"id": 100}, "text": text,
               "date": int(time.time())}
        bot._process_update({"message": msg}, handler or handlers["h"])
        return [r[0] if isinstance(r, tuple) else r for r in replies if r]
    send.handlers = handlers
    return send


# ------------------------------------------------------------------------------------------------ QF-176
class _Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 5, 12, 0, 0, tzinfo=tz or UTC)


def test_qf176_two_reports_in_one_second_get_their_own_id_row_file_and_receipt(typed, db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues", raising=False)
    monkeypatch.setattr(control, "datetime", _Frozen)
    first = typed("/issue the crop cuts the dome")
    second = typed("/issue the music is too loud")
    rows = {i["id"]: i["critique"] for i in db.list_open_issues()}
    assert len(rows) == 2 and sorted(rows.values()) == ["the crop cuts the dome", "the music is too loud"]
    for words, reply in (("the crop cuts the dome", first), ("the music is too loud", second)):
        issue_id = next(i for i, c in rows.items() if c == words)
        report = (tmp_path / "issues" / f"{issue_id}.md").read_text(encoding="utf-8")
        assert report.startswith(f"# {issue_id}\n") and report.rstrip().endswith(words)
        assert len(reply) == 1 and f"<code>{issue_id}</code>" in reply[0] and words in reply[0]   # the receipt names it


def test_qf176_a_report_file_left_by_an_earlier_database_is_never_overwritten(typed, db, tmp_path, monkeypatch):
    issues = tmp_path / "issues"
    issues.mkdir()
    monkeypatch.setattr(config, "ISSUES_DIR", issues, raising=False)
    monkeypatch.setattr(control, "datetime", _Frozen)
    kept = issues / "iss_20261205_120000.md"
    kept.write_text("# iss_20261205_120000\n\n- Status: open\n\n## Report\nan older report\n", encoding="utf-8")
    reply = typed("/issue the caption overlaps the logo")
    assert kept.read_text(encoding="utf-8").endswith("an older report\n")
    (issue,) = db.list_open_issues()
    assert issue["id"] == "iss_20261205_120000_2" and f"<code>{issue['id']}</code>" in reply[0]
    assert (issues / "iss_20261205_120000_2.md").read_text(encoding="utf-8").rstrip().endswith("overlaps the logo")


def test_qf176_simultaneous_reports_from_two_threads_are_both_filed(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues", raising=False)
    monkeypatch.setattr(control, "datetime", _Frozen)
    h = make_command_handler(db, lambda: None, lambda **kw: "")
    gate, replies = threading.Barrier(2), []

    def report(words):
        gate.wait()
        replies.append(h("issue", words))
    threads = [threading.Thread(target=report, args=(w,)) for w in ("first report", "second report")]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    ids = {i["id"] for i in db.list_open_issues()}
    assert len(ids) == 2 and {p.stem for p in (tmp_path / "issues").glob("iss_*.md")} == ids
    assert all(any(f"<code>{i}</code>" in r for r in replies) for i in ids)


# ------------------------------------------------------------------------------------------------ QF-174
def test_qf174_zero_negative_and_past_fourteen_start_nothing_and_say_the_bounds(typed, db):
    asked = []
    typed.handlers["h"] = make_command_handler(db, lambda: None, lambda **kw: "",
                                               produce_batch=lambda n: asked.append(n) or "ok")
    for value in ("0", "-3", "15", "many"):
        reply = typed(f"/produce {value}")
        assert len(reply) == 1 and "from 1 to 14" in reply[0] and "Nothing was started" in reply[0], value
    assert asked == [] and db.get_setting("produce_remaining") is None
    assert main.reserve_batch(db, 0, lambda: pytest.fail("launched"), lambda: None).done is False


def _coordinator(bot, db):
    return SimpleNamespace(telegram_bot=bot, db=db, topic_engine=None,
                           audio_engine=SimpleNamespace(voice_quota=lambda: None), post_due=lambda: None,
                           confirm_posted=None, confirm_not_posted=None, simulate_publish=None)


def _render_handler(db, started, **kw):
    """The command handler with a launcher that records the options each run is started with."""
    def trigger_run(content_format="reel", extra=None):
        started.append(extra)
        return "🎬 Starting"
    return make_command_handler(db, lambda: None, trigger_run, **kw)


class _Scheduler:
    instances = []

    def __init__(self, *a, **k):
        self.jobs = []
        _Scheduler.instances.append(self)

    def add_job(self, func, trigger=None, **kwargs):
        self.jobs.append((func, trigger, kwargs))
        return SimpleNamespace(next_run_time=None)

    def start(self):
        raise KeyboardInterrupt


def _stand_in_handler():
    def handler(command, args):
        return ""
    handler.resume_kept_undos = lambda: 0
    return handler


@pytest.fixture
def daemon(monkeypatch, db):
    """main.py daemon as it starts, its scheduler offline: (settings, produce_batch, trigger_run, scheduler, worker)."""
    import contextlib

    import apscheduler.schedulers.blocking as blocking
    _Scheduler.instances.clear()
    monkeypatch.setattr(blocking, "BlockingScheduler", _Scheduler)
    # Reserving a batch commits the count and stamp in one transaction.
    class Settings:
        get = staticmethod(db.get_setting)
        __getitem__ = staticmethod(db.get_setting)

    settings = Settings()
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False, notify=lambda *a, **k: None,
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = _coordinator(bot, db)
    captured = {}

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, produce=kwargs.get("produce_batch"))
        return _stand_in_handler()
    worker = {"during": None, "calls": [], "status": "simulated"}

    def run_in_worker(*a, **k):
        # Commit the daemon's launch record before acting as its worker.
        if k["dispatch"](lambda: True) is None:
            return {"status": "deferred"}
        worker["calls"].append(k)
        if worker["during"]:
            worker["during"]()
        return {"status": worker["status"]}
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "run_in_worker", run_in_worker)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["daemon", "--time", "07:00", "--dry-run"]) == 0
    return SimpleNamespace(settings=settings, produce=captured["produce"], trigger=captured["trigger"],
                           scheduler=_Scheduler.instances[-1], worker=worker, coordinator=coordinator)


def _runs(scheduler):
    return [(f, k.get("kwargs", {})) for f, t, k in scheduler.jobs if t is None and f.__name__ == "production_run"]


def test_qf174_daemon_a_batch_refused_during_a_run_keeps_the_running_batchs_count(daemon):
    seen = {}

    def during():   # /produce 2 sent while the batch's episode is being made
        seen["reply"] = daemon.produce(2)
        seen["left"] = daemon.settings.get("produce_remaining")
    assert "Producing 4" in daemon.produce(4) and daemon.settings["produce_remaining"] == "3"
    (job, kwargs), = _runs(daemon.scheduler)
    daemon.scheduler.jobs.clear()
    daemon.worker["during"] = during
    job(**kwargs)
    assert "already in progress" in seen["reply"] and seen["reply"].done is False
    assert seen["left"] == "3"                                        # it was "0" (QF-174)
    assert daemon.settings["produce_remaining"] == "2" and len(_runs(daemon.scheduler)) == 1   # the batch goes on


def test_qf174_daemon_two_requests_at_once_reserve_one_batch(daemon):
    gate, replies = threading.Barrier(2), []

    def ask(n):
        gate.wait()
        replies.append(daemon.produce(n))
    threads = [threading.Thread(target=ask, args=(n,)) for n in (2, 3)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    accepted = [r for r in replies if "Producing" in r]
    assert len(accepted) == 1 and len(_runs(daemon.scheduler)) == 1
    n = 2 if "Producing 2" in accepted[0] else 3
    assert daemon.settings["produce_remaining"] == str(n - 1)
    refused = next(r for r in replies if r is not accepted[0])
    assert refused.done is False and daemon.produce(5).done is False   # still the one batch


def _bot(monkeypatch, db):
    """main.py bot up to its first poll, its worker launches offline: (produce_batch, trigger_run, launched)."""
    FakeThread = type("FakeThread", (), {"__init__": lambda self, *a, **k: None, "start": lambda self: None})
    fake_threading = SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    fake_threading.Thread = FakeThread
    monkeypatch.setattr(main, "threading", fake_threading)      # the worker's monitor thread is not started
    captured, launched = {}, []

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, produce=kwargs.get("produce_batch"))
        return _stand_in_handler()

    def stop(handler):
        raise KeyboardInterrupt
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: True, poll_once=stop,
                          notify=lambda *a, **k: None, show_dashboard=lambda *a, **k: None, warm_up=lambda: None,
                          _api=lambda *a, **k: {}, send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = _coordinator(bot, db)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(main, "start_post_ticker", lambda coord, bot, stop=None: None)
    monkeypatch.setattr(main.subprocess, "Popen", lambda cmd, **k: launched.append(cmd) or SimpleNamespace(
        pid=4242, poll=lambda: None, communicate=lambda **kw: ("", ""), returncode=0))
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["bot"]) == 0
    return captured["produce"], captured["trigger"], launched


def test_qf174_bot_a_refused_batch_keeps_the_running_batchs_count(db, monkeypatch):
    produce, trigger, launched = _bot(monkeypatch, db)
    assert "Producing 4" in produce(4) and db.get_setting("produce_remaining") == "3" and len(launched) == 1
    reply = produce(2)                                                # the worker is still running
    assert "already in progress" in reply and reply.done is False
    assert db.get_setting("produce_remaining") == "3" and len(launched) == 1   # it was "0" (QF-174)
    gate, replies = threading.Barrier(2), []

    def ask():
        gate.wait()
        replies.append(produce(3))
    db.set_setting("produce_remaining", "0")
    [t.start() for t in [threading.Thread(target=ask), threading.Thread(target=ask)]]
    deadline = time.monotonic() + 30
    while len(replies) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(launched) == 1 and all(r.done is False for r in replies) and db.get_setting("produce_remaining") == "0"


# ------------------------------------------------------------------------------------------------ QF-173
def test_qf173_bot_mode_render_options_reach_the_worker(db, monkeypatch):
    produce, trigger, launched = _bot(monkeypatch, db)
    trigger(extra=["--topic-id", "02_topic", "--fresh-from", "script"])   # raised TypeError before any launch
    (cmd,) = launched
    assert cmd[cmd.index("--topic-id") + 1] == "02_topic" and cmd[cmd.index("--fresh-from") + 1] == "script"


def test_qf173_daemon_a_named_render_reaches_its_run_with_its_options(daemon, db):
    h = make_command_handler(db, lambda: None, daemon.trigger)
    third = db.list_all_topics()[2]
    text, _ = h("render", "3 fresh script")                          # typed: /render 3 fresh script
    (job, kwargs), = _runs(daemon.scheduler)
    assert kwargs["extra"] == ["--topic-id", third["id"], "--fresh-from", "script"]
    assert "--topic-id" not in text and "fresh-from script" in text and db.get_next_topic()["id"] == third["id"]
    job(**kwargs)
    assert daemon.worker["calls"][-1]["extra"] == ["--topic-id", third["id"], "--fresh-from", "script"]


def test_qf173_the_render_button_starts_exactly_the_topic_it_names(db, monkeypatch):
    # the topic's photo set counted ready: a Render is offered only for one (next release, item (3); test_r3_fixes_b)
    monkeypatch.setattr(control, "render_offer", lambda db_, assets_dir=None: (db_.get_next_topic(), False))
    started = []
    h = _render_handler(db, started)
    text, buttons = control.dashboard_text_and_buttons(db)
    nxt = db.get_next_topic()
    render = next(b for row in buttons for b in row if b["callback_data"].startswith("qrender:"))
    from src.queue_page import on_button
    assert render["text"] == f"🎬 Try {on_button(nxt, 17)} now"
    h(*render["callback_data"].split(":", 1))
    assert started == [["--topic-id", nxt["id"]]]


def test_qf173_an_empty_queue_offers_no_render_and_an_old_number_button_starts_nothing(db):
    started = []
    h = _render_handler(db, started)
    for t in db.list_all_topics():
        db.drop_topic(t["id"])
    text, buttons = control.dashboard_text_and_buttons(db)
    assert not any(b["callback_data"].startswith("qrender:") for row in buttons for b in row)   # it was "qrender:1"
    reply, _ = h("qrender", "1")
    assert "queue is empty" in reply and started == []
    db.requeue_topic(db.list_all_topics()[0]["id"])                  # the queue fills again: the old button is stale
    reply, _ = h("qrender", "1")
    assert "earlier queue" in reply and "nothing was started" in reply and started == []


def test_qf173_a_blocked_topic_starts_zero_workers_and_says_why(db):
    started = []
    h = _render_handler(db, started)
    second = db.list_all_topics()[1]["id"]
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?",
                     (json.dumps({"hold": "sources disputed"}), second))
    reply, _ = h("render", "2")
    assert "on hold: sources disputed" in reply and "Nothing was started" in reply and started == []
    assert db.get_next_topic()["id"] != second                        # not moved to the front either


def test_qf173_a_photo_set_you_held_starts_zero_workers(db, tmp_path):
    from src.credits import save_credits
    started = []
    h = _render_handler(db, started, assets_dir=tmp_path)
    nxt = db.get_next_topic()["id"]
    (tmp_path / nxt).mkdir()
    save_credits(tmp_path / nxt, {"images": [], "reviewed": True, "reviewed_by": "operator"})
    from src.telegram_images import topic_ref
    reply, _ = h("qrender", topic_ref(nxt))
    assert "photo set is not ready" in reply and started == []


# ------------------------------------------------------------------------------------------------ QF-193
def test_qf193_a_drop_is_undone_once_after_a_restart(typed, db):
    assert "Archived" in typed("/queue drop 2")[0]
    restarted = make_command_handler(db, lambda: None, lambda **kw: "")   # a new process: nothing in memory
    reply = typed("/queue undo", restarted)
    assert "Undone" in reply[0] and db.get_topic_by_id("02_topic")["status"] == "queued"
    assert "Nothing to undo" in typed("/queue undo", restarted)[0]
    assert db.get_topic_by_id("02_topic")["status"] == "queued"


def test_qf193_an_old_undo_never_requeues_a_topic_published_since(typed, db):
    typed("/queue drop 2")
    db.requeue_topic("02_topic")                                     # restored by hand, then made and published
    db.record_topic_status("02_topic", "published", run_id="run_x")
    reply = typed("/queue undo")
    assert "Nothing restored" in reply[0]
    topic = db.get_topic_by_id("02_topic")
    assert topic["status"] == "published" and topic["times_published"] == 1
    assert "Nothing to undo" in typed("/queue undo")[0]


def test_qf193_an_old_undo_never_reverses_a_later_change_of_the_same_topic(db):
    h = make_command_handler(db, lambda: None, lambda **kw: "")
    h("drop_topic", "2")                                             # A
    db.requeue_topic("02_topic")
    h("drop_topic", "2")                                             # B, the same topic again
    assert "Undone" in h("undo", "") and db.get_topic_by_id("02_topic")["status"] == "queued"   # B, once
    assert "Nothing restored" in h("undo", "")                       # A: the topic changed since
    assert db.get_topic_by_id("02_topic")["status"] == "queued"
    db.drop_topic("01_topic")
    db.requeue_topic("01_topic")
    db.record_topic_status("01_topic", "in_production")              # restored by hand and being made
    assert "Nothing restored" in h("undo", "") and db.get_topic_by_id("01_topic")["status"] == "in_production"
    assert "Nothing to undo" in h("undo", "")


def test_qf193_a_batch_drop_restores_what_did_not_change_and_keeps_priority(db):
    h = make_command_handler(db, lambda: None, lambda **kw: "")
    assert db.bump_topic("03_topic") and db.get_topic_by_id("03_topic")["priority"] > 0
    h("drop_topic", "2 3")
    db.requeue_topic("02_topic")
    db.record_topic_status("02_topic", "published", run_id="run_y")
    reply = h("undo", "")
    assert "Topic 3" in reply and "1 changed since" in reply
    assert db.get_topic_by_id("02_topic")["status"] == "published"
    third = db.get_topic_by_id("03_topic")
    assert third["status"] == "queued" and third["priority"] > 0       # back where it was, at the front


# ------------------------------------------------------------------------------------------------ round 2 (review)
_TAPS = iter(range(7000, 9000))


def _wired_bot(db, monkeypatch):
    """The bot on an offline Telegram that keeps every call; a job's work runs in place."""
    from tests.test_ui01b_dashboard_in_place import make_bot as make_wired_bot
    bot, wire = make_wired_bot(db, monkeypatch)
    bot.start_operator_job = lambda title, work, **kw: work()
    wire.messages[555] = {"text": "the Queue"}
    return bot, wire


def _tap(bot, handler, data):
    bot._process_update({"callback_query": {"id": f"tap-{next(_TAPS)}", "data": data, "from": {"id": 7},
                                            "message": {"message_id": 555, "chat": {"id": 100}}}}, handler)


def _say(bot, handler, text):
    bot._process_update({"message": {"message_id": next(_TAPS), "text": text, "chat": {"id": 100},
                                     "from": {"id": 7}, "date": int(time.time())}}, handler)


def _shown(wire):
    return " | ".join(d.get("text") or "" for m, d in wire.calls
                      if m in ("sendMessage", "editMessageText", "answerCallbackQuery"))


def test_r2_f1_a_standalone_process_answers_a_render_tap_and_a_typed_render_and_marks_nothing(db, monkeypatch):
    from src.telegram_images import topic_ref
    bot, wire = _wired_bot(db, monkeypatch)
    handler = bot.standalone_handler()
    _tap(bot, handler, "qrender:" + topic_ref(db.get_next_topic()["id"]))
    _say(bot, handler, "/render 2")
    shown = _shown(wire)
    assert "unexpected keyword" not in shown and shown.count("only waiting for a review") == 2, shown
    assert db.get_setting(control.RUN_STARTING_KEY) in (None, "{}")   # nothing was started, so nothing is "starting"


def test_r2_f2_a_batch_whose_run_starts_before_launch_returns_leaves_the_next_produce_free(daemon):
    def run_at_once(func, trigger=None, **kwargs):   # the scheduler thread runs the job before launch() returns
        daemon.scheduler.jobs.append((func, trigger, kwargs))
        if trigger is None and func.__name__ == "production_run":
            daemon.scheduler.jobs.pop()
            func(**kwargs.get("kwargs", {}))
        return SimpleNamespace(next_run_time=None)
    daemon.scheduler.add_job = run_at_once
    assert "Producing 1" in daemon.produce(1) and len(daemon.worker["calls"]) == 1
    second = daemon.produce(1)                                       # nothing runs now: it is accepted
    assert "Producing 1" in second and len(daemon.worker["calls"]) == 2


def _ensure_pool(monkeypatch, ready, calls):
    from src import asset_pipeline

    def ensure_pool(topic, assets_dir=None, beats=None):   # the fetch and the review first_ready runs
        calls.append(topic["id"])
        return ready
    monkeypatch.setattr(asset_pipeline, "ensure_pool", ensure_pool)
    monkeypatch.setattr(asset_pipeline, "not_ready_reason", lambda tid, assets_dir=None: "3 of 9 usable photos")


@pytest.mark.parametrize("ready", [True, False])
def test_r2_f3_a_named_topic_gets_its_pool_made_ready_or_ends_cleanly_and_stays_queued(db, monkeypatch, ready):
    calls, notices = [], []
    _ensure_pool(monkeypatch, ready, calls)
    co = object.__new__(main.PipelineCoordinator)
    co.db, co._alert = db, lambda text, **kw: notices.append((text, kw))
    co.telegram_bot = SimpleNamespace(answer_asked=lambda *a, **k: False)   # rc92: a page to answer on is not open
    topic = db.get_topic_by_id("02_topic")
    result = co._named_topic_not_ready(topic)
    assert calls == ["02_topic"]                                     # fetched and reviewed, as the next topic is
    if ready:
        assert result is None and notices == []
        return
    assert result == {"status": "not_ready", "topic_id": "02_topic", "reason": "3 of 9 usable photos"}
    said = notices[0][0]
    assert "not started" in said.lower() and "3 of 9 usable photos" in said and "stays in the queue" in said
    assert db.get_topic_by_id("02_topic")["status"] == "queued" and not db.list_recent_runs(limit=5)
    assert "not_ready" in main.RUN_COMPLETED_STATUSES                # a clean end: exit 0, never a crash notice


@pytest.mark.parametrize("argv, named", [(["run", "--topic-id", "02_topic"], True),
                                          (["run"], False),
                                          (["run", "--topic-id", "02_topic", "--regenerate-from", "run_a"], False)])
def test_r2_f3_only_a_render_that_names_its_topic_runs_the_named_pool_check(monkeypatch, argv, named):
    seen = {}

    class Coordinator:
        reuse_from = None
        paid_voice_in_dry_run = paid_motion_in_dry_run = False
        telegram_bot = SimpleNamespace(notify=lambda *a, **k: None)
        db = SimpleNamespace(get_setting=lambda key: None)

        def __init__(self, **kw):
            pass

        def _await_reason(self, *a, **k):
            return ""

        def run_cycle(self, topic_id, *a, **kw):
            seen.update(topic=topic_id, named=kw.get("named"))
            return {"status": "not_ready"}
    monkeypatch.setattr(main, "PipelineCoordinator", Coordinator)
    monkeypatch.setattr(main, "regeneration_topic", lambda db, run: "02_topic")
    monkeypatch.setattr(main, "reason_window", lambda *a, **k: 0, raising=False)
    assert main.main(argv) == 0 and seen["named"] is named


def test_r2_f3_run_cycle_ends_a_named_not_ready_topic_before_any_run_is_made(db, monkeypatch):
    calls = []
    _ensure_pool(monkeypatch, False, calls)
    co = object.__new__(main.PipelineCoordinator)
    co.db, co._alert = db, lambda text, **kw: None
    co.telegram_bot = SimpleNamespace(answer_asked=lambda *a, **k: False)
    co.health_checker = SimpleNamespace(run_all=lambda **kw: {"details": {}, "all_passed": True})
    co.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=lambda: None)
    co.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    monkeypatch.setattr(main, "warn_shipped_changes", lambda c: None)
    result = co.run_cycle("02_topic", dry_run=True, named=True)
    assert result["status"] == "not_ready" and calls == ["02_topic"] and not db.list_recent_runs(limit=5)
    assert db.get_topic_by_id("02_topic")["status"] == "queued"


def test_r2_f4_a_double_tap_before_the_run_takes_its_lock_schedules_one_run(daemon, db, monkeypatch):
    from src.telegram_images import topic_ref
    bot, wire = _wired_bot(db, monkeypatch)
    handler = make_command_handler(db, lambda: None, daemon.trigger, produce_batch=daemon.produce)
    token = topic_ref(db.get_next_topic()["id"])
    _tap(bot, handler, "qrender:" + token)
    _tap(bot, handler, "qrender:" + token)                           # the same button again, in the same second
    _say(bot, handler, "/render 2")                                  # and a typed Render of another topic
    _say(bot, handler, "/produce 2")                                 # and a batch
    (job, kwargs), = _runs(daemon.scheduler)
    assert kwargs["extra"] == ["--topic-id", db.get_next_topic()["id"]]
    assert _shown(wire).count("already starting or being made") >= 3, _shown(wire)
    assert daemon.settings.get("produce_remaining") is None


def test_r2_f4_two_taps_handled_at_once_start_one_run(daemon, db):
    from src.telegram_images import topic_ref
    handler = make_command_handler(db, lambda: None, daemon.trigger)
    token, gate, replies = topic_ref(db.get_next_topic()["id"]), threading.Barrier(2), []

    def tap():
        gate.wait()
        replies.append(handler("qrender", token))
    threads = [threading.Thread(target=tap) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(_runs(daemon.scheduler)) == 1
    assert sum("already starting or being made" in r[0] for r in replies) == 1


# ------------------------------------------------------------------------------------------------ round 3 (review)
def _one_db(daemon, db):
    """The daemon's coordinator on the same database the command handler reads (as in production)."""
    daemon.coordinator.db = db


def test_r3_f5_a_render_whose_run_ends_not_ready_leaves_the_next_render_free(daemon, db, monkeypatch):
    from src.telegram_images import topic_ref
    _one_db(daemon, db)
    bot, wire = _wired_bot(db, monkeypatch)
    handler = make_command_handler(db, lambda: None, daemon.trigger, produce_batch=daemon.produce)
    daemon.worker["status"] = "not_ready"
    _tap(bot, handler, "qrender:" + topic_ref(db.get_next_topic()["id"]))
    (job, kwargs), = _runs(daemon.scheduler)
    daemon.scheduler.jobs.clear()
    job(**kwargs)                                                    # ends at once: its photos were not ready
    _tap(bot, handler, "qrender:" + topic_ref(db.get_next_topic()["id"]))   # the photos fixed, Render again
    assert len(_runs(daemon.scheduler)) == 1 and "already starting" not in _shown(wire)
    daemon.scheduler.jobs.clear()
    _say(bot, handler, "/produce 2")                                 # the second Render's run has not ended yet
    assert _runs(daemon.scheduler) == [] and "already starting" in _shown(wire)
    assert db.get_setting("produce_remaining") is None


def test_r3_f5_the_record_ends_once_the_worker_made_its_run_and_the_run_state_takes_over(db):
    from src.telegram_images import topic_ref
    started = []
    h = _render_handler(db, started)
    first = db.get_next_topic()["id"]
    h("qrender", topic_ref(first))
    assert "already starting" in h("qrender", topic_ref(first))[0]
    db.create_run("run_made", first)                                 # the worker made its run and marked the topic
    db.record_topic_status(first, "in_production", run_id="run_made")
    assert "already starting" in h("render", "2")[0]                 # its run is being made: still busy
    db.update_run("run_made", "failed", error="x")
    db.record_topic_status(first, "queued", run_id="run_made")       # it ended: nothing is starting any more
    h("render", "2")
    assert len(started) == 2


def test_r3_f5_a_run_ends_only_records_written_before_it_started(db):
    old = control.mark_run_starting(db, "01_topic")
    assert control.end_run_starting(db, started_before=time.time() - 3600) is False   # a newer Render's: kept
    assert db.get_setting(control.RUN_STARTING_KEY) == old
    assert control.end_run_starting(db, record="something else") is False
    assert control.end_run_starting(db, started_before=time.time() + 1) is True
    assert db.get_setting(control.RUN_STARTING_KEY) == "{}" and control.end_run_starting(db) is False


def test_r3_a_launch_that_raises_leaves_neither_the_batch_flag_nor_the_record(daemon, db):
    _one_db(daemon, db)

    def broken(*a, **k):
        raise RuntimeError("the scheduler is shutting down")
    real, daemon.scheduler.add_job = daemon.scheduler.add_job, broken
    with pytest.raises(RuntimeError):
        daemon.produce(2)
    daemon.scheduler.add_job = real
    assert "Producing 2" in daemon.produce(2) and len(_runs(daemon.scheduler)) == 1   # the flag was cleared
    control_h = make_command_handler(db, lambda: None, lambda **kw: (_ for _ in ()).throw(RuntimeError("down")))
    from src.telegram_images import topic_ref
    with pytest.raises(RuntimeError):
        control_h("qrender", topic_ref(db.get_next_topic()["id"]))
    assert db.get_setting(control.RUN_STARTING_KEY) == "{}"


def test_r3_a_standalone_typed_render_leaves_the_queue_order_as_it_was(db, monkeypatch):
    bot, wire = _wired_bot(db, monkeypatch)
    before = [t["id"] for t in db.ranked_topics()]
    _say(bot, bot.standalone_handler(), "/render 3")
    assert "only waiting for a review" in _shown(wire)
    assert [t["id"] for t in db.ranked_topics()] == before and db.get_topic_by_id("03_topic")["priority"] == 0


def test_r3_a_typed_render_moves_its_topic_to_the_front_once_it_has_started(db):
    started = []
    h = _render_handler(db, started)
    h("render", "3")
    assert started == [["--topic-id", "03_topic"]] and db.get_next_topic()["id"] == "03_topic"
