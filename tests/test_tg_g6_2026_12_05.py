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
    bot._typed_panel = lambda: None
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
def daemon(monkeypatch):
    """main.py daemon as it starts, its scheduler offline: (settings, produce_batch, trigger_run, scheduler, worker)."""
    import contextlib

    import apscheduler.schedulers.blocking as blocking
    _Scheduler.instances.clear()
    monkeypatch.setattr(blocking, "BlockingScheduler", _Scheduler)
    settings = {}
    db = SimpleNamespace(get_setting=settings.get, set_setting=settings.__setitem__)
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False, notify=lambda *a, **k: None,
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = _coordinator(bot, db)
    captured = {}

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured.update(trigger=trigger_run, produce=kwargs.get("produce_batch"))
        return _stand_in_handler()
    worker = {"during": None, "calls": []}

    def run_in_worker(*a, **k):
        worker["calls"].append(k)
        if worker["during"]:
            worker["during"]()
        return {"status": "simulated"}
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(main, "run_in_worker", run_in_worker)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["daemon", "--time", "07:00", "--dry-run"]) == 0
    return SimpleNamespace(settings=settings, produce=captured["produce"], trigger=captured["trigger"],
                           scheduler=_Scheduler.instances[-1], worker=worker)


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


def _bot(monkeypatch, settings):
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
    db = SimpleNamespace(get_setting=settings.get, set_setting=settings.__setitem__)
    coordinator = _coordinator(bot, db)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(main, "start_post_ticker", lambda coord, bot: None)
    monkeypatch.setattr(main.subprocess, "Popen", lambda cmd, **k: launched.append(cmd) or SimpleNamespace(
        pid=4242, poll=lambda: None, communicate=lambda **kw: ("", ""), returncode=0))
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["bot"]) == 0
    return captured["produce"], captured["trigger"], launched


def test_qf174_bot_a_refused_batch_keeps_the_running_batchs_count(monkeypatch):
    settings = {}
    produce, trigger, launched = _bot(monkeypatch, settings)
    assert "Producing 4" in produce(4) and settings["produce_remaining"] == "3" and len(launched) == 1
    reply = produce(2)                                                # the worker is still running
    assert "already in progress" in reply and reply.done is False
    assert settings["produce_remaining"] == "3" and len(launched) == 1   # it was "0" (QF-174)
    gate, replies = threading.Barrier(2), []

    def ask():
        gate.wait()
        replies.append(produce(3))
    settings["produce_remaining"] = "0"
    [t.start() for t in [threading.Thread(target=ask), threading.Thread(target=ask)]]
    deadline = time.monotonic() + 30
    while len(replies) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(launched) == 1 and all(r.done is False for r in replies) and settings["produce_remaining"] == "0"


# ------------------------------------------------------------------------------------------------ QF-173
def test_qf173_bot_mode_render_options_reach_the_worker(monkeypatch):
    produce, trigger, launched = _bot(monkeypatch, {})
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


def test_qf173_the_render_button_starts_exactly_the_topic_it_names(db):
    started = []
    h = _render_handler(db, started)
    text, buttons = control.dashboard_text_and_buttons(db)
    nxt = db.get_next_topic()
    serial = next(i for i, t in enumerate(db.list_all_topics(), 1) if t["id"] == nxt["id"])
    render = next(b for row in buttons for b in row if b["callback_data"].startswith("qrender:"))
    assert render["text"] == f"⚡ Render #{serial} now" and f"Next up: <b>{serial}. {nxt['title']}</b>" in text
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
