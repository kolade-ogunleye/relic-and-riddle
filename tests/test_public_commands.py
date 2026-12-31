"""Every panel the operator was told to type for is a public command (operator, 2026-10-25: "bot says I don't know
/produce"), and /produce works in the daemon, which is what production runs, not only in bot mode."""
import contextlib
from types import SimpleNamespace

import main
from src.control import make_command_handler
from src.telegram_commands import GROUPS, menu


def _stand_in_handler():
    """A command handler stand-in with the real one's start-up hook (TG-G3 K1: main calls it at each bot start)."""
    def handler(command, args):
        return ""
    handler.resume_kept_undos = lambda: 0
    return handler


def test_typed_panels_are_public_commands(db):
    from src.telegram_commands import ALIASES
    public = {entry["command"] for entry in menu()}
    assert {"produce", "posts", "reviews", "queue", "render", "status", "help"} <= public
    # the older names are removed, not half-kept (operator, 2026-10-25); the others are the pages' names of today, which
    # a test of its own types (tests/test_rc94_walk.py)
    assert ALIASES["start"] == ALIASES["home"] == "dashboard" and not {"run", "bump", "drop_topic", "swap"} & set(ALIASES)
    h = make_command_handler(db, lambda: None, lambda: "")
    for command in ("posts", "reviews", "history"):
        reply = h(command, "")
        text = reply[0] if isinstance(reply, tuple) else reply
        assert "Unknown command" not in text, command
    assert h("produce", "3") == "Batch production works while the bot is running."  # wired by bot and daemon


def test_every_public_command_is_handled_or_a_bot_builtin(db):
    # A menu entry the handler does not know would read "Unknown command" after Telegram offered it.
    builtins = {"start", "dashboard", "clear", "jobs", "progress", "help", "issue", "music"}
    h = make_command_handler(db, lambda: None, lambda: "")
    unknown = []
    for command in [name for group in GROUPS.values() for name, _ in group]:
        if command in builtins:
            continue
        reply = h(command, "")
        text = reply[0] if isinstance(reply, tuple) else (reply or "")
        if "Unknown command" in text:
            unknown.append(command)
    assert unknown == []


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


def test_the_daemon_chains_a_produce_batch_after_each_clean_run(monkeypatch, db):
    import apscheduler.schedulers.blocking as blocking
    _Scheduler.instances.clear()
    monkeypatch.setattr(blocking, "BlockingScheduler", _Scheduler)
    from src import control, notifications
    notices, worker_calls = [], []
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False, notify=lambda text, *a, **k: notices.append(text),
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = SimpleNamespace(telegram_bot=bot, db=db, topic_engine=None, audio_engine=SimpleNamespace(voice_quota=lambda: None),
                                  post_due=lambda: None, confirm_posted=None, confirm_not_posted=None, simulate_publish=None)
    captured = {}

    def handler(db_, schedule_text, trigger_run, **kwargs):
        captured["produce"] = kwargs.get("produce_batch")
        return _stand_in_handler()
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", handler)
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(main, "ping_healthcheck", lambda: None)

    def worker(*args, dispatch, **kwargs):
        if dispatch(lambda: True) is None:
            return {"status": "deferred"}
        worker_calls.append(args)
        return outcome

    outcome = {"status": "simulated"}
    monkeypatch.setattr(main, "run_in_worker", worker)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    assert main.main(["daemon", "--time", "07:00", "--dry-run"]) == 0
    scheduler = _Scheduler.instances[-1]
    produce = captured["produce"]
    assert produce is not None

    def run_pending():  # the jobs trigger_run and the batch add: run each production_run once, as scheduled
        pending = [(f, k.get("kwargs") or {}) for f, t, k in scheduler.jobs
                   if t is None and f.__name__ == "production_run"]
        scheduler.jobs = [j for j in scheduler.jobs if not (j[1] is None and j[0].__name__ == "production_run")]
        for f, kwargs in pending:
            f(**{"manual": True, **kwargs})
        return len(pending)

    assert "Producing 3 episode(s)" in produce(3) and db.get_setting("produce_remaining") == "2"
    assert run_pending() == 1 and len(worker_calls) == 1               # the first episode ran
    assert db.get_setting("produce_remaining") == "1" and any("Next episode" in n for n in notices)
    assert run_pending() == 1 and db.get_setting("produce_remaining") == "0"  # the second, chained after the first
    assert run_pending() == 1 and run_pending() == 0                   # the third; nothing after it
    assert len(worker_calls) == 3
    # a crash ends the batch
    outcome = {"status": "crashed", "exit_code": 1}
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda *a, **k: [])
    produce(2)
    run_pending()
    assert db.get_setting("produce_remaining") == "0" and any("Batch stopped" in n for n in notices)
    # Production, 2026-10-28: a resumed review wait (rejecting a 2-day-old card) never moves a batch on, and a batch
    # left over for days is dropped, not continued
    import datetime as _dt
    outcome = {"status": "rejected"}
    produce(2)                                                           # a fresh batch: 1 left after the first
    production_run = next(f for f, t, k in scheduler.jobs if t is None and f.__name__ == "production_run")
    scheduler.jobs = []
    production_run(manual=True, resume="run_old_review")                 # an old review's wait ends: rejected
    assert db.get_setting("produce_remaining") == "1" and not scheduler.jobs   # the batch did not move
    production_run(manual=False)                                         # the daily run is not a batch episode
    assert db.get_setting("produce_remaining") == "1" and not scheduler.jobs
    db.set_setting("produce_started_at", (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=30)).isoformat())
    production_run(manual=True, batch=True)                              # its episode, but the batch is stale
    assert db.get_setting("produce_remaining") == "0" and not scheduler.jobs
    assert notifications.has_open(db, control.BATCH_ENDED_KEY)  # the daemon records the notice before launch
    with db._conn() as conn:
        conn.execute("DELETE FROM settings WHERE key='produce_started_at'")
    assert main.batch_expired(db) is True                                # a batch from before the start was recorded
    assert any("is queued" in n for n in notices) and not any("is starting" in n for n in notices)
