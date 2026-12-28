"""28 days of the real booking code (db, post_schedule, topic_policy, cadence, main's schedule_run and post_due) on
a frozen clock. Stand-ins: which topics are ready, the making of a video, your decision, every upload. Nothing is sent.

    python docs/reviews/rc92-cadence-2026-12-25/simulate.py            the README's tables
    python docs/reviews/rc92-cadence-2026-12-25/simulate.py --trace    one Reel a day, line by line (also runs on the
                                                                       version before this one)
"""
from __future__ import annotations

import json
import logging
import random
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))

ABT, ET = ZoneInfo("Etc/GMT+6"), ZoneInfo("America/New_York")
START = datetime(2027, 1, 4, 0, 0, tzinfo=ABT)   # a Monday
WEEK = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SETTINGS = {"POST_TIMEZONE": "America/New_York", "TIMEZONE": "Etc/GMT+6", "REEL_POST_TIMES": ["12:00", "19:00"],
            "CAROUSEL_DAYS": WEEK, "FACEBOOK_CAROUSEL_DAYS": ["tue", "wed", "thu"], "POST_SCHEDULING": True,
            "FB_PHOTO_CARDS": True,     # rc99: the Facebook days count only while something is posted on the others
            "DAILY_RUN_TIME": "07:00", "TIKTOK_POSTS": False, "PAID_FALLBACK_HEAVY_MONTHLY_USD": 0,
            "PAID_FALLBACK_LIGHT_MONTHLY_USD": 0, "CLAUDE_MONTHLY_BUDGET_USD": 0, "OPENAI_MONTHLY_BUDGET_USD": 0,
            "MEDIA_MONTHLY_BUDGET_USD": 0, "CAROUSEL_GAP_HOURS": 48.0, "CAROUSEL_MAX_AGE_DAYS": 7.0,
            "SENSITIVE_TOPIC_GAP_DAYS": 1, "TELEGRAM_CLEAN_CHAT": True}
REGIONS = ["Europe", "West Asia", "North Africa", "Europe", "South Asia", "North America", "Mesoamerica", "Oceania"]
EVERY = ("pending", "waiting", "published", "unknown", "failed", "cancelled", "expired", "blocked", "posting")


class _Any(type):
    def __instancecheck__(cls, other):
        return isinstance(other, datetime)


class Clock(datetime, metaclass=_Any):
    at = START

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz) if tz else cls.at.replace(tzinfo=None)


def topics(n, sensitive):
    rng = random.Random(7)
    return [{"id": f"t{i:02d}", "title": f"Topic {i:02d}", "hook": "Why build 40 rooms underground?", "location": {},
             "sources": [{"url": "https://source.example/record"}], "region_group": REGIONS[i % len(REGIONS)],
             "sub_theme": f"Theme {i % 11}", "sensitivity": ["deaths"] if rng.random() < sensitive else []}
            for i in range(n)]


class Sim:
    """`ready`: topics ready on the first day; `supply`: ready topics a week after that. `decide(day, n)`: hours until
    your decision on the day's n-th episode and "approve", "reject" or None (never); `made(day, n)`: minutes a run
    takes, or None when it fails; `off`: days the machine is off."""

    def __init__(self, work, put=setattr, ready=40, supply=0, sensitive=0.35, decide=None, made=None, off=(),
                 days=28, one=False, **settings):
        import main
        from src import config, control, db as dbs, notifications, post_schedule, posting_view, topic_intake
        from src import publishable, topic_policy
        try:
            from src import cadence
        except ImportError:   # the version before this one
            cadence = None
        self.main, self.cadence, self.ps, self.pv, self.config = main, cadence, post_schedule, posting_view, config
        for name, value in {**SETTINGS, **settings}.items():
            put(config, name, value)
        put(main, "DAILY_RUN_TIME", "07:00")
        put(main, "POST_SCHEDULING", True)
        for module in filter(None, (main, control, dbs, notifications, post_schedule, posting_view, publishable,
                                    topic_policy, cadence)):
            if hasattr(module, "datetime"):
                put(module, "datetime", Clock)
        self.decide = decide or (lambda day, n: (1.0, "approve"))
        self.made = made or (lambda day, n: 60)
        self.off, self.days, self.ready, self.supply = set(off), days, ready, supply
        work = Path(work)
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        self.work = work
        bank = topics(80, sensitive)
        (work / "bank.json").write_text(json.dumps({"total": len(bank), "topics": bank}), encoding="utf-8")
        Clock.at = START
        self.db = dbs.PipelineDatabase(work / "s.db", work / "bank.json")
        conn = sqlite3.connect(str(self.db.db_path))
        conn.row_factory = sqlite3.Row

        @contextmanager
        def shared():
            with conn:
                yield conn
        self.db._conn, self.conn = shared, conn
        notifications.ensure(self.db)
        self.pool = {t["id"] for t in bank[:ready]}

        def state(t, *a, **k):
            return topic_intake.Intake(topic_intake.IN if t["id"] in self.pool else topic_intake.SHORT)
        put(topic_intake, "state", state)
        put(topic_intake, "states", lambda ts, *a: {t["id"]: state(t) for t in ts})
        self.topic_intake = topic_intake
        self.said, self.reels, self.carousels, self.runs, self.expired = [], {}, {}, [], []
        self.quota, self.stale = (lambda: False), dbs.REVIEW_STALE_PREFIX
        if cadence:   # the switch: one a day as installed, two when you allow it
            cadence.set_allowed(self.db, "1" if one else "2")
        self.restart()

    def restart(self):
        """A new process: nothing but the database is carried over."""
        self.coord = c = self.main.PipelineCoordinator(self.db, schedule_posts=True)
        c.telegram_bot = SimpleNamespace(notify=self._say, stamp_review_outcome=lambda *a, **k: True)
        c._alert = self._say
        c._require_release = c._approval_broken = lambda *a, **k: None
        c._carousel_repeat = lambda *a: None

        def publish(booking, run_id, **k):
            assert run_id not in self.reels, f"{run_id} posted twice"
            self.reels[run_id] = Clock.at
            self.db.update_run(run_id, "published")
            self.db.record_publication(self.db.get_run(run_id)["topic_id"], run_id, "upload-post:reel", "published", {})
            return {"status": "published"}
        c._publish_booking = publish

        def photos(post, run, kind, platforms=("instagram", "facebook"), **k):
            assert post["run_id"] not in self.carousels, f"the carousel of {post['run_id']} posted twice"
            self.carousels[post["run_id"]] = (Clock.at, tuple(platforms))
            self.db.update_scheduled_post(post["id"], "published")
            self.db.record_publication(run["topic_id"], post["run_id"], "upload-post:carousel", "published",
                                       {"platforms": list(platforms)})
            return "published"
        c._post_photos = photos

    def _say(self, text, **k):
        self.said.append((Clock.at, k.get("key") or "", text))

    # ------------------------------------------------------------------ a run and its review
    def start(self, topic, n):
        now, day = Clock.at, (Clock.at - START).days
        run_id = f"run_{topic}_{int(now.timestamp())}"
        folder = self.work / run_id / "carousel"
        folder.mkdir(parents=True)
        (folder / "carousel_slide_01.jpg").write_bytes(b"x")
        self.db.create_run(run_id, topic)
        self.coord.topic_engine.record_status(topic, "in_production", run_id=run_id)
        minutes = self.made(day, n)
        self.runs.append({"run": run_id, "topic": topic, "n": n, "from": now, "to": now + timedelta(
            minutes=minutes or 20), "ok": minutes is not None, "day": day, "state": "making"})

    def step(self):
        now = Clock.at
        for r in self.runs:
            if r["state"] == "making" and r["to"] <= now:
                self.pool.discard(r["topic"])
                if not r["ok"]:
                    r["state"] = "failed"
                    self.db.update_run(r["run"], "failed", error="a stand-in's failure")
                    self.coord.topic_engine.record_status(r["topic"], "failed", run_id=r["run"])
                    continue
                r["state"] = "review"
                self.db.update_run(r["run"], "pending_approval", master_video_path=self.work / r["run"] / "m.mp4",
                                   script_payload={"title": r["topic"]})
                self.db.record_approval(r["run"], r["topic"])
                hours, r["says"] = self.decide(r["day"], r["n"])
                r["at"] = r["to"] + timedelta(hours=hours)
            if r["state"] == "review" and now >= r["to"] + timedelta(hours=12):   # its window closed
                self.db.set_setting(self.stale + r["run"], now.isoformat())
            if r["state"] == "review" and r["says"] and r["at"] <= now:
                r["state"] = r["says"]
                if r["says"] == "approve":   # booked once the Undo time has passed, as its worker does
                    self.db.update_approval_decision(r["run"], "approved", decided_by="you")
                    r["book"] = now + timedelta(minutes=self.config.REVIEW_UNDO_MINUTES)
                else:
                    self.db.update_approval_decision(r["run"], "rejected", decided_by="you")
                    self.coord._settle_decision(r["run"], r["topic"], "rejected")
            elif r.get("book") and r["book"] <= now:
                del r["book"]
                r["slot"] = datetime.fromisoformat(self.coord.schedule_run(r["run"])["scheduled_for"])

    def busy(self):
        return any(r["state"] == "making" for r in self.runs)

    def run(self):
        from src.db import QueueEmpty
        self.two_days = set()
        t, end = START, START + timedelta(days=self.days)
        while t < end:
            day = (t - START).days
            Clock.at = t
            if day in self.off:   # a run that was being made ended with the machine
                for r in self.runs:
                    if r["state"] == "making":
                        r["ok"], r["to"] = False, t
                t += timedelta(minutes=30)
                continue
            clock = t.timetz().replace(tzinfo=None)
            if clock == time(0) and self.supply:
                fresh = [x["id"] for x in self.db.list_all_topics()
                         if x["status"] == "queued" and x["id"] not in self.pool]
                due = int((day + 1) * self.supply / 7) - int(day * self.supply / 7)
                self.pool |= set(fresh[:due])
            if clock == time(3) and self.cadence:
                self.cadence.check(self.db, self._say)
            if clock == time(5):
                self.restart()
            self.step()
            if clock == time(7) and not self.busy():
                try:
                    ranked = self.db.ranked_topics()
                except QueueEmpty:
                    ranked = []
                first = next((x for x in ranked if x["id"] in self.pool), None)
                if first:
                    self.start(first["id"], 1)
            elif self.cadence and not self.busy():
                chosen = self.cadence.plan_second(self.db, self._say, self.quota)
                if chosen:
                    self.cadence.claim(self.db, chosen)
                    self.start(chosen["topic"], 2)
            if self.cadence and self.cadence.two(self.db):
                self.two_days.add(day)
            self.coord.post_due()
            t += timedelta(minutes=10 if time(7) <= clock < time(20) else 30)
        return self

    # ------------------------------------------------------------------ what must hold
    def problems(self):
        """Everything that went wrong, in words ([]: nothing)."""
        out = []
        info = {t["id"]: t for t in self.db.list_all_topics()}
        topic = {r["run"]: info[r["topic"]] for r in self.runs}
        posted = sorted((at, run) for run, at in self.reels.items())
        cars = sorted((at, run, on) for run, (at, on) in self.carousels.items())

        def et(at):
            return at.astimezone(ET)
        days = Counter(et(at).date() for at, _ in posted)
        out += [f"{n} Reels on {d}" for d, n in days.items() if n > 2]
        feed = sorted([(at, "Reel " + r) for at, r in posted] + [(at, "carousel " + r) for at, r, _ in cars])
        out += [f"{b[1]} {b[0] - a[0]} after {a[1]}" for a, b in zip(feed, feed[1:], strict=False)
                if b[0] - a[0] < timedelta(hours=2)]
        for (a, x), (b, y) in zip(posted, posted[1:], strict=False):
            alike = any(topic[x][k] == topic[y][k] for k in ("region_group", "sub_theme"))
            if alike and et(a).date() == et(b).date() and self.by(x)["day"] == self.by(y)["day"]:
                out.append(f"{x} and {y} are alike on {et(a).date()}")
        shown = [(et(at).date(), topic[r]) for at, r in posted] + [(et(at).date(), topic[r]) for at, r, _ in cars]
        shown = [(d, t["id"]) for d, t in shown if t["sensitivity"]]
        out += [f"sensitive {a} and {b} on {d} and {e}" for i, (d, a) in enumerate(shown) for e, b in shown[i + 1:]
                if a != b and abs((d - e).days) <= 1]
        out += [f"the carousel of {r} came {at - self.reels[r]} after its Reel" for at, r, _ in cars
                if at - self.reels[r] < timedelta(hours=48)]
        grids = Counter(et(at).date() for at, _, on in cars if "facebook" in on)
        out += [f"{n} Facebook grids on {d:%a %d %b}" for d, n in grids.items()
                if n > 1 or WEEK[d.weekday()] not in self.config.FACEBOOK_CAROUSEL_DAYS]
        for a, b in zip(self.runs, self.runs[1:], strict=False):
            if b["from"] < a["to"] and a["ok"]:
                out.append(f"{b['run']} began while {a['run']} was made")
        booked = {p["run_id"] for p in self.db.list_scheduled_posts(EVERY) if p["kind"] == "reel" and p["status"] in (
            "pending", "published")}
        out += [f"{r['run']} was approved and has no slot" for r in self.runs if r["state"] == "approve"
                and r["run"] not in booked and "book" not in r]
        for r in self.runs:   # an approval made in time keeps its slot: only one too late for its last slot moves on
            if r["n"] == 1 and r.get("slot") and et(r["slot"]).date() > et(r["at"]).date() and not topic[r["run"]][
                    "sensitivity"] and et(r["at"]).hour < 11 and self.others_that_day(r, booked=et(r["at"]).date()) < 2:
                out.append(f"{r['run']} was approved in time and lost its day")
        second = Counter(r["day"] for r in self.runs if r["n"] == 2)
        out += [f"{n} second episodes on day {d}" for d, n in second.items() if n > 1]
        return out

    def others_that_day(self, run, booked):
        """How many other Reels had a slot on that day."""
        return sum(r is not run and r.get("slot") is not None and r["slot"].astimezone(ET).date() == booked
                   for r in self.runs)

    def by(self, run_id):
        return next(r for r in self.runs if r["run"] == run_id)

    def numbers(self):
        posts = self.db.list_scheduled_posts(EVERY)
        cars = [p for p in posts if p["kind"] == "carousel"]
        lags = [(at - self.reels[r]).total_seconds() / 86400 for r, (at, _) in self.carousels.items()]
        return {"reels": len(self.reels),
                "booked": sum(p["kind"] == "reel" and p["status"] == "pending" for p in posts),
                "two": len(self.two_days), "second": sum(r["n"] == 2 for r in self.runs),
                "carousels": len(self.carousels),
                "grids": sum("facebook" in on for _, on in self.carousels.values()),
                "waiting": sum(p["status"] == "waiting" for p in cars),
                "expired": sum(p["status"] == "expired" for p in cars), "lag": max(lags, default=0),
                "changes": [f"{at:%d %b}: {'two' if 'Two Reels' in t else 'one'}" for at, k, t in self.said
                            if k == "reels-per-day"]}

    def trace(self):
        posts = sorted(self.db.list_scheduled_posts(EVERY), key=lambda p: p["id"])
        return [f"{p['id']} {p['run_id']} {p['kind']} {p['status']} {p['due_at']} "
                + json.dumps(p.get("detail"), sort_keys=True) for p in posts] + [
                f"reel {r} {at.isoformat()}" for r, at in self.reels.items()] + [
                f"carousel {r} {at.isoformat()} {on}" for r, (at, on) in self.carousels.items()] + [
                f"said {at.isoformat()} {k} {t}" for at, k, t in self.said]

    def close(self):
        self.conn.close()


def late_first(day, n):
    return (5.5, "approve") if n == 1 and day % 3 == 0 else (1.0, "approve")


def mixed(seed):
    def decide(day, n):
        rng = random.Random(f"{seed} {day} {n}")
        return rng.choice([0.5, 1, 2, 5, 9, 26]), rng.choices(["approve", "reject", None], [8, 1, 1])[0]

    def made(day, n):
        rng = random.Random(f"{seed} made {day} {n}")
        return None if rng.random() < 0.12 else rng.choice([30, 60, 90, 180])
    return {"decide": decide, "made": made, "off": {random.Random(seed).randrange(3, 25)}, "supply": 10}


def main_(argv):
    logging.disable(logging.WARNING)
    rows = [("0 ready", {"ready": 0}), ("5 ready", {"ready": 5}), ("13 ready", {"ready": 13}),
            ("14 ready", {"ready": 14}), ("14 ready, 5 more a week", {"ready": 14, "supply": 5}),
            ("14 ready, 14 more a week", {"ready": 14, "supply": 14}), ("40 ready", {"ready": 40}),
            ("40 ready, 14 more a week", {"ready": 40, "supply": 14}),
            ("the same, held at one a day", {"ready": 40, "supply": 14, "one": True}),
            ("the same, no sensitive topic", {"ready": 40, "supply": 14, "sensitive": 0}),
            ("the same, first approved 5.5 h late every third day", {"ready": 40, "supply": 14, "decide": late_first}),
            ("the same, two days off", {"ready": 40, "supply": 14, "off": {9, 10}}),
            *((f"mixed {s}: late, rejected, failed, a day off", {"ready": 40, **mixed(s)}) for s in range(3))]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        if "--trace" in argv:
            for name, kw in rows[:3] + rows[-3:]:   # never 14 ready: one a day by itself, the switch as it comes
                kw = {**kw, "ready": min(13, kw["ready"]), "supply": min(5, kw.get("supply", 0))}
                sim = Sim(Path(work) / "s", **kw).run()
                print("#", name, *sim.trace(), sep="\n")
                sim.close()
            return
        print("| Four weeks | nights counted two | Reels posted, booked | second episodes | carousels posted, waiting, "
              "expired | Facebook grids | longest wait | said | wrong |\n|---|---|---|---|---|---|---|---|---|")
        for name, kw in rows:
            sim = Sim(Path(work) / "s", **kw).run()
            n = sim.numbers()
            print(f"| {name} | {n['two']} | {n['reels']}, {n['booked']} | {n['second']} | {n['carousels']}, "
                  f"{n['waiting']}, {n['expired']} | {n['grids']} | {n['lag']:.1f} d | "
                  f"{'; '.join(n['changes']) or 'nothing'} | "
                  f"{'; '.join(sim.problems()) or 'nothing'} |", flush=True)
            sim.close()


if __name__ == "__main__":
    main_(sys.argv[1:])
