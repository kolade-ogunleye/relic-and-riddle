"""A week of the daemon working by itself, on a clock that is moved: the real daemon wiring (main's jobs), records,
queue, retry rules and limits. Stand-ins: which topics are ready, the making of a video, your decision, every service.
Nothing is sent, bought or posted.

    python docs/reviews/rc98-autopilot-2026-12/week.py     the README's table"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import time as real_time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

if __name__ == "__main__":
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]

ABT = ZoneInfo("Etc/GMT+6")
START = datetime(2027, 1, 4, 0, 0, tzinfo=ABT)   # a Monday
BUG = "RuntimeError: Script rejected by guardrail: 'graphic: {n}' is not in the fact sheet"
TICK = timedelta(minutes=10)


class _Any(type):
    def __instancecheck__(cls, other):
        return isinstance(other, datetime)


class Clock(datetime, metaclass=_Any):
    at = START

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz) if tz else cls.at.replace(tzinfo=None)


def fake_time():
    return SimpleNamespace(**{**{k: getattr(real_time, k) for k in dir(real_time) if not k.startswith("_")},
                              "time": lambda: Clock.at.timestamp(), "sleep": lambda s: None})


class Scheduler:
    last = None

    def __init__(self, *a, **k):
        self.jobs, self.once = [], []
        Scheduler.last = self

    def add_job(self, func, trigger=None, **k):
        (self.once if trigger is None else self.jobs).append((func, trigger, k))
        return SimpleNamespace(next_run_time=None)

    def start(self):
        raise KeyboardInterrupt


class Week:
    """`outcome(topic, day, sim)`: "" for a finished video, or the exception a run ends with. `ready`: how many topics
    can be made; `at`: {hours since Monday 0:00: what happens then (a call with the week)}; `minutes`: a run's length."""

    def __init__(self, work, put, outcome=lambda topic, day, sim: "", ready=12, at=None, minutes=40, late=False,
                 days=7, off=()):
        import main
        from src import autopilot, cadence, config, control, db as dbs, notifications, recovery, today, topic_intake
        self.main, self.autopilot, self.recovery, self.put = main, autopilot, recovery, put
        for name, value in {"POST_SCHEDULING": True, "TIMEZONE": "Etc/GMT+6", "POST_TIMEZONE": "America/New_York",
                            "REEL_POST_TIMES": ["12:00", "19:00"], "DAILY_RUN_TIME": "07:00", "ANTHROPIC_API_KEY": "",
                            "PAID_FALLBACK_HEAVY_MONTHLY_USD": 60, "PAID_FALLBACK_LIGHT_MONTHLY_USD": 0,
                            "OPENAI_MONTHLY_BUDGET_USD": 0, "MEDIA_MONTHLY_BUDGET_USD": 0, "AUTOPILOT_DAY_USD": 8.0,
                            "AUTOPILOT_STARTS_PER_DAY": 3, "TELEGRAM_CLEAN_CHAT": True}.items():
            put(config, name, value)
        put(main, "POST_SCHEDULING", True)
        put(main, "TIMEZONE", "Etc/GMT+6")
        from src import post_schedule, topic_policy
        for module in (main, autopilot, cadence, control, dbs, notifications, recovery, topic_policy, post_schedule,
                       today):
            if hasattr(module, "datetime"):
                put(module, "datetime", Clock)
        for module in (main, today, notifications, dbs):
            put(module, "time", fake_time())
        # the daemon's threads (accounts, polling) are not started: nothing is asked of any service
        still = SimpleNamespace(start=lambda: None, is_alive=lambda: False)
        put(main, "threading", SimpleNamespace(**{**{k: getattr(threading, k) for k in dir(threading)
                                                     if not k.startswith("__")}, "Thread": lambda *a, **k: still}))
        Clock.at = START
        self.outcome, self.at, self.minutes, self.late, self.days = outcome, dict(at or {}), minutes, late, days
        self.off = tuple(off)
        self.label = "v98"
        put(__import__("src.release_info", fromlist=["x"]), "release_label", lambda *a: self.label)
        bank = [{"id": f"t{i:02d}", "title": f"Topic {i:02d}", "hook": "Why?", "location": {}, "sources": [],
                 "region_group": f"R{i % 5}", "sub_theme": f"S{i % 7}"} for i in range(20)]
        work = Path(work)
        (work / "bank.json").write_text(json.dumps({"total": len(bank), "topics": bank}), encoding="utf-8")
        self.db = dbs.PipelineDatabase(work / "w.db", work / "bank.json")
        self.conn = conn = sqlite3.connect(str(self.db.db_path))   # one connection: a week is a thousand looks
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous = OFF")

        @contextmanager
        def shared():
            with conn:
                yield conn
        self.db._conn = shared
        notifications.ensure(self.db)
        self.pool = {t["id"] for t in bank[:ready]}
        IN, SHORT = topic_intake.IN, topic_intake.SHORT

        def state(t, *a, **k):
            return topic_intake.Intake(IN if t["id"] in self.pool else SHORT)
        put(topic_intake, "state", state)
        put(topic_intake, "pictures", lambda tid, *a: state({"id": tid}))
        self.sets: dict[str, str] = {}
        put(recovery, "_set_of", lambda tid: self.sets.get(tid, "first"))
        self.said, self.runs, self.empty = [], [], 0
        c = main.PipelineCoordinator(self.db, schedule_posts=True)
        c.telegram_bot = SimpleNamespace(
            notify=self._say, register_commands=lambda: None, is_configured=lambda: False, warm_up=lambda: None,
            show_dashboard=lambda *a, **k: None, _api=lambda *a, **k: {}, send_photo=None, send_audio=None,
            delete_message=None, chat_id="1", finish_progress_card=lambda *a, **k: True, pictures=None,
            service_stopped=lambda: None)
        c.audio_engine = SimpleNamespace(voice_quota=lambda: None, eleven_key="")
        c.rerender_refusal = lambda run_id: None
        self.coord = c
        put(main, "PipelineCoordinator", lambda **k: c)
        put(main, "make_command_handler", lambda *a, **k: SimpleNamespace(resume_kept_undos=lambda: 0))
        def worker(*a, **k):   # a fault of this stand-in is no failed run
            try:
                return self.worker(*a, **k)
            except Exception as e:
                self.faults.append(repr(e))
                raise
        self.faults: list[str] = []
        put(main, "run_in_worker", worker)
        put(main, "ping_healthcheck", lambda *a: None)
        put(__import__("src.env_sync", fromlist=["x"]), "sync_on_start", lambda *a: "")   # it writes a .env
        put(control, "startup_dashboard_card", lambda *a, **k: ("", []))
        put(__import__("src.resume_points", fromlist=["x"]), "worth_resuming", lambda *a: self.late)
        put(__import__("apscheduler.schedulers.blocking", fromlist=["x"]), "BlockingScheduler", Scheduler)
        self.boot()

    def boot(self):
        """The daemon starts: nothing but the database is carried over."""
        self.main.main(["daemon", "--time", "07:00"])
        s = Scheduler.last
        named = {f.__name__: f for f, _, _ in s.jobs}
        self.daily, self.own = named["production_run"], named["own_start"]
        self.scheduler = s
        self.day_jobs = [named[n] for n in ("day_work",) if n in named]

    def _say(self, text, *a, **k):
        from src import notifications
        self.said.append((Clock.at, k.get("key") or "", text))
        head, section = notifications.parse(text), k.get("section") or k.get("group")
        notifications.post(self.db, section if section in ("needs", "info") else "info",
                           k.get("key") or text[:20], head[1] or "x", head[3], actions=k.get("actions") or (),
                           replace=bool(k.get("replace")), matter=k.get("matter"))

    def worker(self, content_format, dry_run, schedule_posts, extra=None, resume=None, **k):
        from src import topic_intake
        assert not dry_run and "--auto-approve" not in (extra or [])
        now, extra = Clock.at, extra or []
        if resume:
            run_id = resume
            tid = self.db.get_run(run_id)["topic_id"]
            self.db.update_run(run_id, "producing", error="")
        else:
            try:
                ranked = topic_intake.for_today(self.db.ranked_topics())
            except self.main.QueueEmpty:
                ranked = []
            tid = extra[extra.index("--topic-id") + 1] if "--topic-id" in extra else next(
                (t["id"] for t in ranked if t["id"] in self.pool), None)
            if tid is None:
                return {"status": "queue_empty", "detail": "No topic is ready."}
            run_id = f"run_{tid}_{int(now.timestamp())}"
            self.db.create_run(run_id, tid)
        self.db.record_topic_status(tid, "in_production", run_id=run_id)
        day = (now - START).days
        failure = self.outcome(tid, day, self)
        Clock.at = now + timedelta(minutes=20 if failure else self.minutes)
        self.runs.append((now, tid, "failed" if failure else "made", "resume" if resume else "version" if
                          "--regenerate-from" in extra else "new"))
        self.db.record_media_usage("elevenlabs", "a voice", 0.4 if failure else 1.5, run_id=run_id, units=2215)
        if not failure:
            self.db.update_run(run_id, "pending_approval", error="")
            self.db.record_approval(run_id, tid)
            return {"status": "pending_approval", "run_id": run_id}
        if isinstance(failure, str):
            failure = RuntimeError(failure)
        if isinstance(failure, SystemError):   # the process died: the daemon's own clean-up speaks for it
            from src.telegram_bot import INTERRUPTED_ERROR
            self.db.update_run(run_id, "failed", error=INTERRUPTED_ERROR)
            self.db.record_topic_status(tid, "queued", run_id=run_id)
            return {"status": "crashed", "exit_code": 1}
        self.db.update_run(run_id, "failed", error=f"{type(failure).__name__}: {failure}")
        self.coord._topic_after_failure(run_id, tid, failure)
        return {"status": "failed", "error": str(failure)}

    def step(self):
        while self.scheduler.once:
            f, _, k = self.scheduler.once.pop(0)
            if f.__name__ in ("own_start", "production_run"):
                f(**(k.get("kwargs") or {}))

    def run(self):
        t, fired = START, set()
        while t < START + timedelta(days=self.days):
            Clock.at = max(t, Clock.at)
            hours = (Clock.at - START).total_seconds() / 3600
            for h in sorted(self.at):
                if h <= hours and h not in fired:
                    fired.add(h)
                    self.at[h](self)
            if not any(a <= hours < b for a, b in self.off):
                if (t.hour, t.minute) == (7, 0):
                    self.daily(content_format="dual")
                elif t.minute % 10 == 0:
                    self.own()
                for job in self.day_jobs:
                    job()
                self.step()
            while t <= Clock.at - TICK or t < START:
                t += TICK
            t += TICK
        assert not self.faults, self.faults
        return self

    # what the week came to
    def release(self, label):
        self.label = label
        self.boot()

    def days_with(self):
        return [sum(1 for at, _, how, _ in self.runs if how == "made" and (at - START).days == d)
                for d in range(self.days)]

    def starts(self):
        return [sum(1 for at, *_ in self.runs if (at - START).days == d) for d in range(self.days)]

    def rings(self):
        return [k for _, k, t in self.said if k in ("autopilot-stopped", "queue-empty", "no-video")]

    def decided(self):
        with self.db._conn() as conn:
            return conn.execute("SELECT (SELECT COUNT(*) FROM approvals WHERE decision <> 'pending') + (SELECT COUNT(*) "
                                "FROM scheduled_posts) + (SELECT COUNT(*) FROM publications)").fetchone()[0]


def outage(first, last):
    """The writing service is out from hour `first` to hour `last` of the week."""
    def outcome(topic, day, sim):
        from src.llm import ProviderUnavailable
        hours = (Clock.at - START).total_seconds() / 3600
        return ProviderUnavailable("Gemini did not answer") if first <= hours < last else ""
    return outcome


def bug(topics=None):
    def outcome(topic, day, sim):
        hit = topics is None or topic in topics
        return BUG.format(n=int(topic[1:]) + 3) if hit and sim.label == "v98" else ""
    return outcome


def scenarios():
    def fill(sim):
        sim.pool = {"t03", "t04", "t05", "t06"}
    return {
        "all in order": {},
        "a service is out for 30 hours from Tuesday 06:00": {"outcome": outage(30, 60)},
        "the same, its script kept": {"outcome": outage(30, 60), "late": True},
        "a bug fails every topic; the next version on Thursday 12:00": {
            "outcome": bug(), "at": {84: lambda s: s.release("v99")}},
        "a bug fails two topics; the next version on Thursday 12:00": {
            "outcome": bug({"t00", "t01"}), "at": {84: lambda s: s.release("v99")}},
        "no topic is ready until Wednesday 14:00": {"ready": 0, "at": {62: fill}},
        "the bot is restarted after every failure": {
            "outcome": lambda t, d, s: BUG.format(n=1) if t in ("t00", "t01") and s.scheduler.once.append(
                (s.boot, None, {})) is None and s.label == "v98" else ""},
    }


def main_():
    import logging
    logging.disable(logging.CRITICAL)
    saved = []

    def put(module, name, value):
        saved.append((module, name, getattr(module, name)))
        setattr(module, name, value)
    print("| The week | Videos made, Mon to Sun | Runs started | Rang | Topics given back by themselves | Decided, booked "
          "or posted |\n|---|---|---|---|---|---|")
    for name, kw in scenarios().items():
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            sim = Week(work, put, **kw).run()
            failed = {t for _, t, how, _ in sim.runs if how == "failed"}
            back = sorted(t for t in failed if any(x[1] == t and x[2] == "made" for x in sim.runs))
            print(f"| {name} | {' '.join(map(str, sim.days_with()))} | {' '.join(map(str, sim.starts()))} | "
                  f"{', '.join(sim.rings()) or 'nothing'} | {len(back)} of {len(failed)} | {sim.decided()} |", flush=True)
            sim.conn.close()
        while saved:
            module, name_, value = saved.pop()
            setattr(module, name_, value)


if __name__ == "__main__":
    main_()
