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
from collections import Counter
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
RINGS = ("standstill", "autopilot-stopped", "queue-empty", "no-video", "fail")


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
    can be made; each day at 11:00 a Reel you approved the week before goes out; at 20:00 you approve what waits, but not
    on the days you are `away`, each takes the next free day at 11:00 and goes out then; `at`: {hours since Monday 0:00: what happens then (a call with the week)}; `minutes`: a run's length."""

    def __init__(self, work, put, outcome=lambda topic, day, sim: "", ready=12, at=None, minutes=40, late=False,
                 days=7, off=(), failure_usd=1.0, away=(), stock=0, voiced=False):
        import main
        from src import autopilot, cadence, config, control, db as dbs, notifications, recovery, standstill, today
        from src import topic_intake
        self.main, self.autopilot, self.recovery, self.put = main, autopilot, recovery, put
        for name, value in {"POST_SCHEDULING": True, "TIMEZONE": "Etc/GMT+6", "POST_TIMEZONE": "America/New_York",
                            "REEL_POST_TIMES": ["12:00", "19:00"], "DAILY_RUN_TIME": "07:00", "ANTHROPIC_API_KEY": "",
                            "PAID_FALLBACK_HEAVY_MONTHLY_USD": 60, "PAID_FALLBACK_LIGHT_MONTHLY_USD": 0,
                            "OPENAI_MONTHLY_BUDGET_USD": 0, "MEDIA_MONTHLY_BUDGET_USD": 0, "AUTOPILOT_DAY_USD": 8.0,
                            "AUTOPILOT_NO_VIDEO_USD": 5.0,
                            "AUTOPILOT_STARTS_PER_DAY": 3, "TELEGRAM_CLEAN_CHAT": True}.items():
            put(config, name, value)
        put(main, "POST_SCHEDULING", True)
        put(main, "TIMEZONE", "Etc/GMT+6")
        from src import post_schedule, topic_policy
        import src.stock
        for module in (main, src.stock, autopilot, cadence, control, dbs, notifications, recovery, topic_policy, post_schedule,
                       today, standstill):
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
        self.off, self.failure_usd, self.away, self.out = tuple(off), failure_usd, set(away), []
        self.voiced, self.voices = voiced, []   # a run that failed had its voice; the runs a voice was bought for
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
        self.said, self.runs = [], []
        for d in range(7):   # an older Reel for each day of the week, approved and booked
            run = f"run_old_{d}"
            self.db.create_run(run, f"t{19 - d}")
            self.db.update_run(run, "scheduled")
            self.db.record_topic_status(f"t{19 - d}", "scheduled", run_id=run)
            conn.execute("INSERT INTO approvals (run_id, topic_id, decision, created_at) VALUES (?, ?, 'approved', ?)",
                         (run, f"t{19 - d}", (START - timedelta(days=3)).isoformat()))
            conn.execute("UPDATE runs SET created_at = ?1, updated_at = ?1 WHERE run_id = ?2",
                         ((START - timedelta(days=3)).isoformat(), run))
        self.stock = stock
        self.db.set_setting("stock-target", str(stock))
        put(src.stock, "hold", lambda db, run: self.holds.get(run, ""))   # what the release's checks say of a review
        self.holds: dict[str, str] = {}
        if stock:   # nothing is booked at the start: the stock begins empty
            for d in range(7):
                self.db.update_run(f"run_old_{d}", "published")
        self.before = self._decided()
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
                if (dispatch := k.pop("dispatch", None)) and dispatch(lambda: True) is None:
                    return {"status": "deferred"}
                return self.worker(*a, **k)
            except Exception as e:
                self.faults.append(repr(e))
                raise
        self.faults: list[str] = []
        put(main, "run_in_worker", worker)
        put(main, "ping_healthcheck", lambda *a: None)
        put(main, "_report_interrupted", lambda *a: None)
        put(__import__("src.env_sync", fromlist=["x"]), "sync_on_start", lambda *a: "")   # it writes a .env
        put(control, "startup_dashboard_card", lambda *a, **k: ("", []))
        put(__import__("src.resume_points", fromlist=["x"]), "worth_resuming", lambda *a: self.late)
        put(autopilot, "_disk_short", lambda: False)   # not this computer's
        put(recovery, "_voiced", lambda *a: self.voiced)
        put(__import__("apscheduler.schedulers.blocking", fromlist=["x"]), "BlockingScheduler", Scheduler)
        self.boot()

    def boot(self):
        """The daemon starts: nothing but the database is carried over."""
        self.main.main(["daemon", "--time", "07:00"])
        s = Scheduler.last
        named = {f.__name__: f for f, _, _ in s.jobs}
        self.daily, self.own, self.reconcile = (named[n] for n in ("production_run", "own_start", "reconcile_runs"))
        self.scheduler = s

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
        self.db.set_setting("run_started:" + run_id, now.isoformat())   # as main.claim_run
        day = (now - START).days
        failure = self.outcome(tid, day, self)
        Clock.at = now + timedelta(minutes=20 if failure else self.minutes)
        self.runs.append((now, tid, "failed" if failure else "made", "resume" if resume else "version" if
                          "--regenerate-from" in extra else "new"))
        if not (resume and self.voiced):   # else it goes on with the voice it has
            self.voices.append(run_id)
            self.db.record_media_usage("elevenlabs", "a voice", self.failure_usd if failure else 1.65, run_id=run_id,
                                       units=2215)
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
        from src import notifications   # the failure's own message, as the bot writes it
        if notifications.post(self.db, "needs", f"fail:{run_id}", "Run failed", "why", run=run_id)["push"]:
            self.said.append((Clock.at, "fail", "Run failed"))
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
            self.you(t)
            for d in range(int(hours // 24) + 1):
                if hours >= d * 24 + 11 and (self.db.get_run(f"run_old_{d}") or {}).get("status") == "scheduled":
                    self.db.update_run(f"run_old_{d}", "published")
                    self.db.record_topic_status(f"t{19 - d}", "published", run_id=f"run_old_{d}")
            if not any(a <= hours < b for a, b in self.off):
                if (t.hour, t.minute) == (7, 0):
                    self.daily(content_format="dual")
                elif t.minute % 10 == 0:
                    self.own()
                self.step()
                self.reconcile()
                self.step()
            while t <= Clock.at - TICK or t < START:
                t += TICK
            t += TICK
        assert not self.faults, self.faults
        return self

    def you(self, t):
        if (t.hour, t.minute) == (20, 0) and (t - START).days not in self.away:
            for run, _ in self.db.waiting_reviews():
                free = max([t.replace(hour=11), *(datetime.fromisoformat(p["due_at"]) for p in
                                                self.db.list_scheduled_posts(("pending",)))]) + timedelta(days=1)
                self.db.update_run(run, "scheduled")
                self.db.record_topic_status(self.db.get_run(run)["topic_id"], "scheduled", run_id=run)
                with self.db._conn() as conn:
                    conn.execute("UPDATE approvals SET decision = 'approved' WHERE run_id = ?", (run,))
                self.db.add_scheduled_post(run, "reel", free.isoformat(), [])
                self.before += 2   # your decision and its booking
        for post in self.db.list_scheduled_posts(("pending",)):
            if datetime.fromisoformat(post["due_at"]) <= Clock.at:
                run = post["run_id"]
                self.db.update_scheduled_post(post["id"], "published")
                self.db.update_run(run, "published")
                self.db.record_topic_status(self.db.get_run(run)["topic_id"], "published", run_id=run)
                self.out.append((t - START).days)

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
        return [k for _, k, t in self.said if k in RINGS]

    def first_ring(self):
        at = next((at for at, k, _ in self.said if k in RINGS), None)
        return f"{at:%a}, day {(at - START).days + 1}" if at else "never"

    def cost(self):
        rows = self.conn.execute("SELECT created_at, cost_usd FROM media_usage").fetchall()
        return [round(sum(usd for at, usd in rows if (datetime.fromisoformat(at) - START).days == d), 2)
                for d in range(self.days)]

    def decided(self):
        """Decisions, bookings and posts the week added of its own."""
        return self._decided() - self.before

    def _decided(self):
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


FAULTS = ("the colour of the roof is wrong", "beat seven repeats itself", "no verb in line two", "a date is said twice",
          "the river is not named", "it ends without a question", "the map lacks its pin", "a credit is missing",
          "the cover's words are too many", "the scale is off", "the hook has too many words", "the tone is dry")


def in_its_own_words(topic, day, sim):
    """A bug that fails every topic, each in other words."""
    return f"Script rejected by guardrail: {FAULTS[int(topic[1:]) % 12]}" if sim.label == "v98" else ""


def no_line(first, last):
    """The voice service cannot be reached; no outage is recorded, only the error of the connection."""
    def outcome(topic, day, sim):
        hours = (Clock.at - START).total_seconds() / 3600
        return ConnectionError("HTTPSConnectionPool(host='voice.example', port=443): Max retries exceeded") if (
            first <= hours < last) else ""
    return outcome


def starved(topic, day, sim):
    """Three topics with too few facts, each its own fault."""
    return f"FactStarvedTopicError: Topic '{topic}' yielded only 4 verified facts" if topic in ("t00", "t01", "t02") else ""


def one_in_three(topic, day, sim):
    """Every third run fails, each for a reason of its own."""
    return f"Script rejected by guardrail: {FAULTS[int(topic[1:]) % 12]}" if len(sim.runs) % 3 == 1 else ""


def no_picture(topic, day, sim):
    """One topic's line has no picture after its voice was made, until its set has changed."""
    from src.visual_engine import MissingAssetsError
    return MissingAssetsError("Reel photo coverage: a photo shown again: beat 10 repeats beat 9") if (
        topic == "t00" and topic not in sim.sets) else ""


def scenarios():
    def fill(sim):
        sim.pool = {"t03", "t04", "t05", "t06"}
    return {
        "all in order": {},
        "a service is out for 30 hours from Tuesday 06:00": {"outcome": outage(30, 60)},
        "the same, its script kept": {"outcome": outage(30, 60), "late": True},
        "a bug fails every topic; the next version on Thursday 12:00": {
            "outcome": bug(), "at": {84: lambda s: s.release("v99")}},
        "a bug fails every topic, each in other words; the next version on Thursday 12:00": {
            "outcome": in_its_own_words, "at": {84: lambda s: s.release("v99")}},
        "a bug fails two topics; the next version on Thursday 12:00": {
            "outcome": bug({"t00", "t01"}), "at": {84: lambda s: s.release("v99")}},
        "no topic is ready until Wednesday 14:00": {"ready": 0, "at": {62: fill}},
        "the voice service cannot be reached on Monday 07:00 to 09:00": {"outcome": no_line(7, 9)},
        "three topics have too few facts": {"outcome": starved},
        "pictures missing after the voice; more arrive on Wednesday 12:00": {
            "outcome": no_picture, "voiced": True, "at": {60: lambda s: s.sets.update(t00="more")}},
        "a service is out for 21 days": {"outcome": outage(0, 24 * 21), "days": 21},
        "a stock of 3, one run in three fails": {"outcome": one_in_three, "stock": 3},
        "a stock of 3, and for 14 days nobody decides": {"stock": 3, "days": 14, "away": range(14)},
        "the bot is restarted after every failure": {
            "outcome": lambda t, d, s: BUG.format(n=1) if t in ("t00", "t01") and s.scheduler.once.append(
                (s.boot, None, {})) is None and s.label == "v98" else ""},
    }


def short(values):
    """'1 1 1 0' for a week; a longer time as '3 ×4, 1 ×17'."""
    from itertools import groupby
    if len(values) <= 7:
        return " ".join(map(str, values))
    return ", ".join(f"{v} ×{len(list(g))}" for v, g in groupby(values))


def main_():
    import logging
    logging.disable(logging.CRITICAL)
    saved = []

    def put(module, name, value):
        saved.append((module, name, getattr(module, name)))
        setattr(module, name, value)
    print("| The week | Videos made, Mon to Sun | Runs started | Cost each day, $ | First ring | Rings | Days without a post from "
          "Tuesday on, with a stock | Topics given back by themselves | Decided, booked or posted by the bot |\n|---|---|---|---|---|---|---|---|---|")
    for name, kw in scenarios().items():
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            sim = Week(work, put, **kw).run()
            failed = {t for _, t, how, _ in sim.runs if how == "failed"}
            back = [t for t in failed if (sim.db.get_topic_by_id(t) or {})["status"] not in ("failed", "fact_starved")]
            rings = Counter(sim.rings())
            print(f"| {name} | {short(sim.days_with())} | {short(sim.starts())} | "
                  f"{short([f'{x:.2f}' for x in sim.cost()])} | {sim.first_ring()} | "
                  f"{', '.join(f'{k} ×{n}' for k, n in rings.items()) or 'none'} | "
                  f"{sim.days - 1 - len(set(sim.out)) if sim.stock else '-'} | {len(back)} of {len(failed)} | "
                  f"{sim.decided()} |", flush=True)
            sim.conn.close()
        while saved:
            module, name_, value = saved.pop()
            setattr(module, name_, value)


if __name__ == "__main__":
    main_()
