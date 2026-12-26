"""rc86 carousel lane: the measurements of its acceptance, on the real code, and the screens they are read from.

    python docs/reviews/rc86-carousel-2026-12-20/measure.py <repo root> <work folder> [part ...]

<repo root> is the code measured: this branch, or a clean checkout of its base (acc59587) for the "before" column.
Parts: today, consumers, booking, deadline, capacity, replay, screens (default: all). Prints JSON; `screens` also
writes the rendered screens, replies and notices to <work folder>/screens.txt. Nothing is written in the repository
beyond what importing the application creates in its own ignored folders. No network (sockets refused), no .env,
fresh SQLite databases in the work folder, a frozen clock, a carousel "posts" by recording its booking as published.

Settings as production's are inferred (not read): audience zone America/New_York, Reels 12:00 / 19:00, carousels
Tue-Thu at the other time, gap 48 h, age 7 d (the code's defaults); the operator's zone is UTC-6, labelled ABT.

The fixture is the carousel bookings of 2026-12-20 14:00 ABT (the investigation's table); its titles are the real
episodes' so that the screens read as the operator saw them. tests/test_rc86_carousel_order.py runs the same
functions under pytest.
"""
import hashlib
import html
import inspect
import itertools
import json
import shutil
import sqlite3
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

SETTINGS = {"CAROUSEL_DAYS": ["tue", "wed", "thu"], "CAROUSEL_GAP_HOURS": 48.0, "CAROUSEL_MAX_AGE_DAYS": 7.0,
            "REEL_POST_TIMES": ["12:00", "19:00"], "SENSITIVE_TOPIC_GAP_DAYS": 1,
            "POST_TIMEZONE": "America/New_York", "TIMEZONE": "Etc/GMT+6", "TIMEZONE_LABEL": "ABT",
            "TELEGRAM_CLEAN_CHAT": False, "FB_TEXT_POSTS": False, "FB_PHOTO_CARDS": False, "TIKTOK_POSTS": False}
ABT = timezone(timedelta(hours=-6))
EVERY = ("waiting", "pending", "published", "expired", "failed", "cancelled", "unknown", "blocked", "posting")


def at(text):
    """'2026-12-22 11:00' ABT -> aware datetime."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=ABT)


def abt(when):
    return when.astimezone(ABT).strftime("%a %d %b %H:%M") if when else None


# Carousel bookings in booking order, each with when its run was made (the time its label shows) and its Reel:
# (state, time ABT). 2026-12-20 14:00 ABT, after the second episode's Reel posted.
TODAY_NOW = at("2026-12-20 14:00")
TODAY = [
    {"run": "gol_gumbaz", "title": "Gol Gumbaz", "made": "2026-12-18T19:32:00+00:00",
     "reel": ("booked", at("2026-12-22 11:00"))},
    {"run": "richat", "title": "Richat", "made": "2026-12-18T21:19:00+00:00",
     "reel": ("posted", at("2026-12-20 11:01"))},
    {"run": "voynich", "title": "The Medieval Book", "made": "2026-12-18T22:56:00+00:00",
     "reel": ("booked", at("2026-12-21 18:00"))},
    {"run": "colossi", "title": "Colossi", "made": "2026-12-20T09:28:00+00:00",
     "reel": ("booked", at("2026-12-23 18:00"))},
]
EXPECTED = {"richat": at("2026-12-22 18:00"), "voynich": at("2026-12-24 18:00"),
            "gol_gumbaz": at("2026-12-29 11:00"), "colossi": at("2026-12-30 18:00")}
# Two more episodes approved that afternoon take the next free Reel days: six carousels, and the sixth's three slots
# all go to carousels whose deadlines are earlier. One more episode than slots.
MORE = TODAY + [
    {"run": "ep5", "title": "Episode five", "made": "2026-12-20T20:02:00+00:00",
     "reel": ("booked", at("2026-12-24 11:00"))},
    {"run": "ep6", "title": "Episode six", "made": "2026-12-20T20:04:00+00:00",
     "reel": ("booked", at("2026-12-25 18:00"))},
]
# 2026-12-18 17:00 ABT as far as it is known (the investigation's replay): four carousels, three slots before every
# deadline. The first is the remake that was let expire that day; Gol Gumbaz's Reel was then booked for Sat 19 Dec.
DEC18_NOW = at("2026-12-18 17:00")
DEC18 = [
    {"run": "lycurgus", "title": "Lycurgus Cup", "made": "2026-12-16T20:10:00+00:00",
     "reel": ("posted", at("2026-12-17 18:01"))},
    {"run": "gol_gumbaz", "title": "Gol Gumbaz", "made": "2026-12-18T19:32:00+00:00",
     "reel": ("booked", at("2026-12-19 18:00"))},
    {"run": "richat", "title": "Richat", "made": "2026-12-18T21:19:00+00:00",
     "reel": ("booked", at("2026-12-20 11:00"))},
    {"run": "voynich", "title": "The Medieval Book", "made": "2026-12-18T22:56:00+00:00",
     "reel": ("booked", at("2026-12-21 18:00"))},
]


def _shared_connection(path):
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")

    @contextmanager
    def shared():
        with conn:   # commits on success, rolls back on exception, as PipelineDatabase._conn
            yield conn
    shared.close = conn.close
    return shared


class Bench:
    """The application on a frozen clock with production's slot settings. `put(owner, name, value)` sets a module
    attribute for the run (setattr from the command line, monkeypatch.setattr under pytest)."""

    def __init__(self, work, put=setattr):
        import main
        from src import carousel_lazy, config, control, post_schedule, posting_view
        self.main, self.config, self.control, self.ps, self.pv = main, config, control, post_schedule, posting_view
        self.work = Path(work)
        for name, value in SETTINGS.items():
            put(config, name, value)

        class Clock(datetime):
            at = None

            @classmethod
            def now(cls, tz=None):
                return cls.at.astimezone(tz) if tz else cls.at.astimezone().replace(tzinfo=None)
        self.clock = Clock
        for module in (posting_view, main, control, post_schedule):
            put(module, "datetime", Clock)
        put(carousel_lazy, "plan_problem", lambda run_dir: None)   # a Redraw's checks: nothing is drawn here
        put(carousel_lazy, "discard", lambda run_dir: None)
        self.dbs = []

    def close(self):
        for db in self.dbs:
            if hasattr(db._conn, "close"):
                db._conn.close()
        self.dbs = []

    # ------------------------------------------------------------------ the fixture
    def build(self, name, episodes, now):
        """A database holding `episodes` as they stood at `now`: each run with its Reel (booked, or posted), and
        its waiting carousel. Returns (db, {run: its ids})."""
        from src.db import PipelineDatabase
        ps = self.ps
        self.built = getattr(self, "built", 0) + 1
        folder = self.work / f"{self.built:02d}-{name}"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        topics = [{"id": e["run"], "title": e["title"], "hook": "Why build 40 rooms underground?", "location": {},
                   "sources": [{"url": "https://source.example/record"}], "region_group": "sample", "sensitivity": []}
                  for e in episodes]
        bank = folder / "topics.json"
        bank.write_text(json.dumps({"total": len(topics), "topics": topics}), encoding="utf-8")
        db = PipelineDatabase(folder / "s.db", bank)
        db._conn = _shared_connection(db.db_path)
        self.dbs.append(db)
        self.clock.at = now
        ids = {}
        for e in episodes:
            run_id = "run_" + e["run"]
            db.create_run(run_id, e["run"])
            run_dir = folder / run_id
            run_dir.mkdir()
            (run_dir / "slide.jpg").write_bytes(b"x")
            db.update_run(run_id, "scheduled", master_video_path=run_dir / "m.mp4",
                          script_payload={"title": e["title"]})
            state, when = e["reel"]
            slot = ps.reel_time(when.astimezone(ps.tz()).date())
            reel = db.add_scheduled_post(run_id, "reel", slot.astimezone(UTC).isoformat(), [])
            car = db.add_scheduled_post(run_id, "carousel", None, [str(run_dir / "slide.jpg")], status="waiting")
            with db._conn() as conn:
                conn.execute("UPDATE runs SET created_at = ? WHERE run_id = ?", (e["made"], run_id))
                conn.execute("UPDATE scheduled_posts SET created_at = ?, updated_at = ? WHERE run_id = ?",
                             (e["made"], e["made"], run_id))
            ids[e["run"]] = {"car": car, "reel": reel, "run_id": run_id, "slot": slot}
            if state == "posted":
                self.reel_posted(db, ids[e["run"]], when)
        return db, ids

    def reel_posted(self, db, one, when):
        db.update_run(one["run_id"], "published")
        db.update_scheduled_post(one["reel"], "published", detail={"posted_at": when.astimezone(UTC).isoformat()})
        db.record_publication(db.get_run(one["run_id"])["topic_id"], one["run_id"], "upload-post:reel", "published", {})
        with db._conn() as conn:
            conn.execute("UPDATE publications SET created_at = ? WHERE id = (SELECT MAX(id) FROM publications)",
                         (when.astimezone(UTC).isoformat(),))
            conn.execute("UPDATE scheduled_posts SET updated_at = ? WHERE id = ?",
                         (when.astimezone(UTC).isoformat(), one["reel"]))

    def coordinator(self, db):
        """The real coordinator; its notices are recorded and nothing is uploaded."""
        coord = self.main.PipelineCoordinator(db, schedule_posts=True)
        coord.said, coord.posted_at = [], {}

        def alert(text, buttons=None, group=None):
            coord.said.append((self.clock.at, text, buttons, group))
        coord._alert = alert

        def post_photos(post, run, kind):
            coord.posted_at[post["id"]] = self.ps.carousel_time(self.clock.at.astimezone(self.ps.tz()).date())
            db.update_scheduled_post(post["id"], "published")
            db.record_publication(run["topic_id"], post["run_id"], f"upload-post:{kind}", "published", {})
            return "published"
        coord._post_photos = post_photos
        coord._require_release = lambda *a, **k: None          # Post now's checks and upload: stand-ins
        coord._approval_broken = lambda run_id: None

        def publish_booking(booking_id, run_id, **k):
            db.update_run(run_id, "published")
            db.record_publication(db.get_run(run_id)["topic_id"], run_id, "upload-post:reel", "published", {})
            return {"status": "published"}
        coord._publish_booking = publish_booking
        return coord

    # ------------------------------------------------------------------ plan and action
    def plan(self, db, ids, now):
        """What the screens predict at `now`: posting_view.carousel_outlook's plan, by run."""
        self.clock.at = now
        out = self.pv.carousel_outlook(db, now)
        return {name: out["plan"].get(one["car"]) for name, one in ids.items()}, out

    def daemon(self, coord, ids, episodes, now, until, every=None, late=timedelta(minutes=1)):
        """The real slot loop (PipelineCoordinator._post_carousel_if_due) from `now` to `until`: a pass a minute
        before and at every carousel slot, a minute after it, at 05:00 and 17:00, and a minute after every Reel
        (optionally every `every` minutes); each booked Reel posts `late` after its slot. Returns {run: the slot its
        carousel posted at, or None}."""
        ps, db = self.ps, coord.db
        events = sorted((e["reel"][1] + late, e["run"]) for e in episodes
                        if e["reel"][0] == "booked" and e["reel"][1] + late > now)   # those still to post
        times, day = set(), now.astimezone(ps.tz()).date()
        while datetime.combine(day, datetime.min.time(), ps.tz()) <= until:
            times |= {datetime.combine(day, datetime.min.time().replace(hour=h), ps.tz()) for h in (5, 17)}
            slot = ps.carousel_time(day)
            if slot:
                times |= {slot - timedelta(minutes=1), slot, slot + timedelta(minutes=1)}
            day += timedelta(days=1)
        times |= {when + timedelta(minutes=1) for when, _ in events} | {now}
        if every:
            t = now
            while t <= until:
                times.add(t)
                t += timedelta(minutes=every)
        with db._conn() as conn:
            out = conn.execute("SELECT COALESCE(MAX(id), 0) FROM publications").fetchone()[0]
        coord.seen = {}   # slot -> the run the plan named for it a minute before
        for t in sorted(x for x in times if now <= x <= until):
            while events and events[0][0] <= t:
                when, name = events.pop(0)
                self.reel_posted(db, ids[name], when)
            self.clock.at = t
            slot = ps.carousel_time(t.astimezone(ps.tz()).date())
            if slot and t == slot - timedelta(minutes=1):
                named = self.pv.carousel_outlook(db, t)["plan"]
                coord.seen[slot] = next((n for n, one in ids.items() if named.get(one["car"]) == slot), None)
            coord._post_carousel_if_due(t)
            with db._conn() as conn:   # it went out at the clock's time, not at the real one of this run
                conn.execute("UPDATE publications SET created_at = ? WHERE id > ?", (t.astimezone(UTC).isoformat(), out))
                out = conn.execute("SELECT COALESCE(MAX(id), 0) FROM publications").fetchone()[0]
        return {name: coord.posted_at.get(one["car"]) for name, one in ids.items()}

    def due_rows(self, db):
        """Every Reel and TikTok booking's time (acceptance 2: none changes)."""
        return sorted((p["id"], p["kind"], p["due_at"]) for p in db.list_scheduled_posts(EVERY)
                      if p["kind"] in ("reel", "tiktok"))

    def carousel(self, db, one):
        return next(p for p in db.list_scheduled_posts(EVERY) if p["id"] == one["car"])

    def needs(self, coord, one=None, acts=False):
        """The Needs-you notices sent (about one episode's carousel; `acts`: those offering Let it expire)."""
        label = f"<b>{html.escape(coord.db.run_label(one['run_id']))}</b>" if one else ""
        return [n for n in coord.said if n[3] == "needs" and label in n[1] and (not acts or any(
            b.get("callback_data", "").startswith("carexpire:") for row in n[2] or [] for b in row))]

    def expiry_notes(self, coord, db, one):
        """The notices saying this carousel expired (rc86: one Info item; before: none)."""
        label = html.escape(db.run_label(one["run_id"]))
        return [n for n in coord.said if n[3] != "needs" and "Carousel expired" in n[1] and label in n[1]]

    # ------------------------------------------------------------------ what each consumer names
    def slots_ahead(self, now, days=16):
        out, day = [], now.astimezone(self.ps.tz()).date()
        for _ in range(days):
            slot = self.ps.carousel_time(day)
            if slot and slot + timedelta(hours=3) > now:
                out.append(slot)
            day += timedelta(days=1)
        return out

    def named(self, text, now):
        """The carousel slots a line of text names (as the operator reads them)."""
        text = text.replace(" audience)", ")")   # an episode's page says the audience's time shorter
        return [s for s in self.slots_ahead(now) if self.ps.fmt(s).replace(" audience)", ")") in text]

    def posting_line(self, db, post, out):
        """What Posting says of a carousel that waits (rc93: src/posting_page.py): its slot, or that it waits for one."""
        from src import posting_page
        ahead = posting_page.upcoming(db, self.control._episode_bookings(db), out)
        at = next(slot for slot, _, p in ahead if p["id"] == post["id"])
        return self.ps.fmt(at) if at else f"waiting: {posting_page._brief(db, at, post, out)}"

    def on_slots(self, db, label, now):
        """The carousel slots the Slots screen (three weeks of it) shows this episode's carousel in."""
        found = []
        for week in (0, 1, 2):
            day = None
            for line in self.pv.slots_screen(db, week, now)[0].splitlines():
                if line.startswith("<b>") and line.endswith("</b>"):
                    day = line[3:-4]
                elif "🖼 Carousel" in line and label in line:
                    found += [s for s in self.slots_ahead(now, 23) if abt(s)[:10] == day and abt(s)[11:] in line]
        return found

    def receipt(self, coord, db, one, now):
        """The "🖼 Carousel" line of the approval receipt, as it would be written now for this booking. On the base
        there is no helper: its expression (main._book_followers) is evaluated as it stands there."""
        ps = self.ps
        post = self.carousel(db, one)
        state, reel_at = ps.carousel_reel(db, post)
        reel_slot = one["slot"] if state == "booked" else now
        if hasattr(coord, "_carousel_words"):
            return "🖼 Carousel" + coord._carousel_words(post, now, reel_slot)[0]
        car = ps.first_carousel_slot(reel_at, now=reel_slot)
        gap = f"{self.config.CAROUSEL_GAP_HOURS:g} h"
        return (f"🖼 Carousel: {ps.fmt(car)} (its first carousel slot {gap} after the Reel)" if car else
                f"🖼 Carousel: its last carousel slot ({self.config.CAROUSEL_MAX_AGE_DAYS:g} days after the Reel, "
                f"or its first slot {gap} after it) has passed, so it won't post")

    def consumers(self, db, ids, now, coord=None):
        """For each waiting carousel: the slot the plan gives it and the slot each screen and reply names for it."""
        pv = self.pv
        coord = coord or self.coordinator(db)
        plan, out = self.plan(db, ids, now)
        rows = {}
        for name, one in ids.items():
            post = self.carousel(db, one)
            label = html.escape(db.run_label(one["run_id"]))
            episode = pv.posting_episode(db, one["run_id"])[0]
            block = episode[episode.index("🖼 <b>Carousel</b>"):]
            slot_line = next((x for x in block.splitlines() if x.startswith(("  Goes out:", "  Waiting"))), "")
            line = self.posting_line(db, post, out)
            says = {
                "Posting line": line,
                "Episode screen": slot_line,
                "Approval receipt": self.receipt(coord, db, one, now),
            }
            # a wait names its deadline and the slot it lost, never a slot of its own
            names = {k: [] if "aiting" in v else self.named(v, now) for k, v in says.items()}
            names["Slots"] = self.on_slots(db, html.escape(db.run_name_within(one["run_id"], 26)), now)
            rows[name] = {"plan": plan[name], "says": says, "names": names,
                          "agree": all(v == ([plan[name]] if plan[name] else []) for v in names.values())}
        return rows

    def on_status(self, db, ids, now):
        """{run: the slots Status's "Upcoming posts" names for its carousel} (it lists the first six posts)."""
        self.clock.at = now
        status = self.control.status_text(db, None)
        out = {}
        for name, one in ids.items():
            label = html.escape(db.run_label(one["run_id"]))
            line = next((x for x in status.splitlines() if "◦ Carousel" in x and label in x), None)
            if line is not None:
                out[name] = [] if "aiting" in line else self.named(line, now)
        return out


# ------------------------------------------------------------------ parts
def part_today(bench):
    """Acceptance 1, 2 and 8 on the fixture: the plan, the first pass's notices, the slot loop run to 2 Jan."""
    db, ids = bench.build("today", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    before = bench.due_rows(db)
    plan, out = bench.plan(db, ids, TODAY_NOW)
    coord._post_carousel_if_due(TODAY_NOW)       # the first pass after the release is installed
    first_pass = len(coord.said)
    posted = bench.daemon(coord, ids, TODAY, TODAY_NOW, at("2027-01-02 23:00"))
    deadlines = {n: bench.ps.carousel_deadline(bench.ps.carousel_reel(db, bench.carousel(db, one))[1])
                 for n, one in ids.items()}
    days = [s.date() for s in posted.values() if s]
    return {
        "plan": {n: abt(s) for n, s in plan.items()},
        "plan_is_the_expected": plan == EXPECTED,
        "planned": sum(1 for s in plan.values() if s), "of": len(plan),
        "waits": len(out["waits"]),
        "notices_on_first_pass": first_pass,
        "posted": {n: abt(s) for n, s in posted.items()},
        "posted_at_planned_slot": sum(1 for n in plan if plan[n] and posted[n] == plan[n]),
        "posted_by_deadline": sum(1 for n, s in posted.items() if s and s <= deadlines[n]),
        "notices_to_2_jan": len(coord.said),
        "one_carousel_a_day": len(days) == len(set(days)),
        "due_rows": len(before), "due_rows_unchanged": before == bench.due_rows(db),
        "due_rows_sha256": hashlib.sha256(json.dumps(before).encode()).hexdigest()[:16],
    }


def part_consumers(bench):
    """Acceptance 3: every consumer's slot for each carousel of the fixture, Post now and Redraw included."""
    db, ids = bench.build("consumers", TODAY, TODAY_NOW)
    rows = bench.consumers(db, ids, TODAY_NOW)
    out = {n: {"plan": abt(r["plan"]), "names": {k: [abt(s) for s in v] for k, v in r["names"].items()},
               "agree": r["agree"]} for n, r in rows.items()}
    # Post now, on each Reel still booked: the reply's slot against the plan once the Reel has posted
    for name in ("gol_gumbaz", "voynich", "colossi"):
        db, ids = bench.build("postnow", TODAY, TODAY_NOW)
        coord = bench.coordinator(db)
        reply = str(coord.post_now(ids[name]["run_id"]))
        plan, _ = bench.plan(db, ids, TODAY_NOW)
        said = bench.named(reply, TODAY_NOW)
        out[name]["names"]["Post now reply"] = [abt(s) for s in said]
        out[name]["plan_after_post_now"] = abt(plan[name])
        out[name]["agree"] = out[name]["agree"] and said == ([plan[name]] if plan[name] else [])
    # Redraw, on the one carousel whose Reel has posted (only such a carousel can have been held at its slot)
    db, ids = bench.build("redraw", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    db.update_scheduled_post(ids["richat"]["car"], "failed", detail={"held": True, "error": "held at its slot: x"})
    reply = str(coord.redraw_carousel(ids["richat"]["car"]))
    plan, _ = bench.plan(db, ids, TODAY_NOW)
    said = bench.named(reply, TODAY_NOW)
    out["richat"]["names"]["Redraw reply"] = [abt(s) for s in said]
    out["richat"]["plan_after_redraw"] = abt(plan["richat"])
    out["richat"]["agree"] = out["richat"]["agree"] and said == [plan["richat"]]
    # Status lists the first six posts to come: on the fixture, Reels. Read on Tue 22 Dec 12:00 ABT,
    # when two Reels have posted as booked and its six lines hold the four carousels, against the plan of that moment
    db, ids = bench.build("consumers-status", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    bench.daemon(coord, ids, TODAY, TODAY_NOW, at("2026-12-22 12:00"))
    then, _ = bench.plan(db, ids, at("2026-12-22 12:00"))
    for name, said in bench.on_status(db, ids, at("2026-12-22 12:00")).items():
        out[name]["names"]["Status (Tue 22 Dec 12:00)"] = [abt(s) for s in said]
        out[name]["plan_on_tue_22_dec"] = abt(then[name])
        out[name]["agree"] = out[name]["agree"] and said == ([then[name]] if then[name] else [])
    # the posted slot: the slot loop, run to 2 Jan
    db, ids = bench.build("consumers-daemon", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    plan, _ = bench.plan(db, ids, TODAY_NOW)
    posted = bench.daemon(coord, ids, TODAY, TODAY_NOW, at("2027-01-02 23:00"))
    for name in out:
        out[name]["names"]["Posted slot"] = [abt(posted[name])] if posted[name] else []
        out[name]["agree"] = out[name]["agree"] and posted[name] == plan[name]
    return {"rows": out, "all_agree": all(r["agree"] for r in out.values()),
            "carousels_agreeing": sum(1 for r in out.values() if r["agree"]), "of": len(out)}


def part_booking(bench):
    """Acceptance 9: with one more episode than slots, the Needs-you notice is there within one pass of the booking
    (its actions come once its Reel has posted); each expiry leaves exactly one Info notice; receipts equal the plan
    for today's four carousels. Notices are counted as the earlier chat sends them (TELEGRAM_CLEAN_CHAT off: one
    message while booked, one with the actions once posted); in the clean chat both are the one item of the
    booking's key (tests/test_rc86_carousel_order.py reads the items)."""
    def told(db, ids, coord, episodes, now, until):
        plan, out = bench.plan(db, ids, now)
        left_out = [n for n, s in plan.items() if s is None]
        coord._post_carousel_if_due(now)                                 # one pass after the bookings
        first = {n: len(bench.needs(coord, ids[n])) for n in left_out}
        posted = bench.daemon(coord, ids, episodes, now, until, every=120)
        expired = [n for n, one in ids.items() if bench.carousel(db, one)["status"] == "expired"]
        return {
            "planned": sum(1 for s in plan.values() if s), "without_a_slot": left_out,
            "notices_after_one_pass": first,
            "notices_per_carousel": {n: len(bench.needs(coord, ids[n])) for n in ids},
            "of_which_with_actions": {n: len(bench.needs(coord, ids[n], acts=True)) for n in ids},
            "posted": sum(1 for s in posted.values() if s), "expired": expired,
            "expiry_notices_per_expired": {n: len(bench.expiry_notes(coord, db, ids[n])) for n in expired},
            "stored_reason": {n: bench.carousel(db, ids[n])["detail"].get("reason") for n in expired},
            "plan_vs_action_mismatches": sum(1 for slot, name in coord.seen.items()
                                             if name != next((n for n, s in posted.items() if s == slot), None)),
            "slots_checked": len(coord.seen),
            "load_line": bench.pv.load_line(out) if hasattr(bench.pv, "load_line") else None,
        }
    db, ids = bench.build("more", MORE, TODAY_NOW)
    result = {"six_carousels": told(db, ids, bench.coordinator(db), MORE, TODAY_NOW, at("2027-01-09 23:00"))}
    db, ids = bench.build("dec18", DEC18, DEC18_NOW)
    result["dec18_four_carousels_three_slots"] = told(db, ids, bench.coordinator(db), DEC18, DEC18_NOW,
                                                      at("2027-01-02 23:00"))
    db, ids = bench.build("receipts", TODAY, TODAY_NOW)
    rows = bench.consumers(db, ids, TODAY_NOW)
    result["receipts_equal_plan"] = sum(
        1 for r in rows.values() if r["names"]["Approval receipt"] == ([r["plan"]] if r["plan"] else []))
    result["receipts_of"] = len(rows)
    return result


def part_deadline(bench):
    """Acceptance 10: a Reel whose carousel slot one week later is exactly at its deadline. The fixture's first
    carousel has it (Reel booked Tue 22 Dec 11:00, the slot Tue 29 Dec 11:00); its Reel posts exactly on its slot,
    so the deadline stays that slot to the second."""
    db, ids = bench.build("deadline", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    plan, _ = bench.plan(db, ids, TODAY_NOW)
    one = ids["gol_gumbaz"]
    booked_deadline = bench.ps.carousel_deadline(bench.ps.carousel_reel(db, bench.carousel(db, one))[1])
    posted = bench.daemon(coord, ids, TODAY, TODAY_NOW, at("2027-01-02 23:00"), late=timedelta(0))
    deadline = bench.ps.carousel_deadline(bench.ps.carousel_reel(db, bench.carousel(db, one))[1])
    return {"planned": abt(plan["gol_gumbaz"]), "deadline_while_booked": abt(booked_deadline),
            "deadline_once_posted": abt(deadline), "slot_is_exactly_the_deadline": plan["gol_gumbaz"] == deadline,
            "posted": abt(posted["gol_gumbaz"]), "forecast_equals_action": posted["gol_gumbaz"] == plan["gol_gumbaz"],
            "all_four_posted_as_planned": posted == plan}


# ------------------------------------------------------------------ a model of the slot loop, on the real order
def _order(bench):
    """The real posting_view._rank as the model's order: the carousel a slot takes among those that may take it."""
    ps, rank = bench.ps, bench.pv._rank
    new = "deadline" in inspect.signature(rank).parameters

    def first(cand):
        def key(c):
            post = {"id": c["id"], "detail": {}}
            return rank(post, ps.carousel_deadline(c["reel_at"]), c["reel_at"]) if new else rank(post)
        return max(cand, key=key)
    return first


def _newest(cand):
    return max(cand, key=lambda c: c["id"])


def slots_from(bench, start, end):
    ps = bench.ps
    out, day = [], start.astimezone(ps.tz()).date()
    while day <= end.astimezone(ps.tz()).date():
        slot = ps.carousel_time(day)
        if slot and start <= slot <= end:
            out.append(slot)
        day += timedelta(days=1)
    return out


def model(bench, cars, first, start, end):
    """The slot loop over time: at each carousel slot the carousel `first` picks among those whose Reel has posted
    and whose window holds the slot. cars: {"name", "id" (booking order), "reel_at"}. Returns {name: slot or None}."""
    ps, got = bench.ps, {}
    for slot in slots_from(bench, start, end):
        cand = [c for c in cars if c["name"] not in got and c["reel_at"] <= slot
                and ps.carousel_may_take(slot, c["reel_at"])]
        if cand:
            got[first(cand)["name"]] = slot
    return {c["name"]: got.get(c["name"]) for c in cars}


def part_capacity(bench):
    """Acceptance 5: 12 weeks from Mon 4 Jan 2027, every weekly pattern of k Reel days; each Reel posts a minute
    after its slot; counted: the Reels of weeks 3-10. Share of carousels posted, by the real order and newest first."""
    ps = bench.ps
    monday = datetime(2027, 1, 4, tzinfo=ps.tz()).date()
    start = datetime.combine(monday, datetime.min.time(), ps.tz())
    end = datetime.combine(monday + timedelta(days=7 * 13), datetime.min.time(), ps.tz())
    real = _order(bench)
    out = {}
    for k in range(1, 8):
        patterns = list(itertools.combinations(range(7), k))
        row = {"patterns": len(patterns), "lapses": 0, "patterns_with_a_lapse": 0, "share": [], "newest_share": [],
               "below_newest": 0}
        for pattern in patterns:
            cars = []
            for w in range(12):
                for d in pattern:
                    slot = ps.reel_time(monday + timedelta(days=7 * w + d))
                    cars.append({"name": f"w{w}d{d}", "id": len(cars), "reel_at": slot + timedelta(minutes=1),
                                 "week": w})
            counted = [c for c in cars if 2 <= c["week"] <= 9]
            got, old = model(bench, cars, real, start, end), model(bench, cars, _newest, start, end)
            hit = sum(1 for c in counted if got[c["name"]])
            was = sum(1 for c in counted if old[c["name"]])
            row["lapses"] += len(counted) - hit
            row["patterns_with_a_lapse"] += hit < len(counted)
            row["share"].append(hit / len(counted))
            row["newest_share"].append(was / len(counted))
            row["below_newest"] += hit < was
        row["share_min"], row["share_max"] = round(min(row["share"]), 4), round(max(row["share"]), 4)
        row["newest_share_mean"] = round(sum(row["newest_share"]) / len(patterns), 4)
        row["share_mean"] = round(sum(row.pop("share")) / len(patterns), 4)
        row.pop("newest_share")
        out[f"{k}_a_week"] = row
    return out


def part_replay(bench):
    """Acceptance 6 (the model on the real order): Oct/Nov with the Reel times of production's publications, the
    state of 18 Dec, and today's bookings with the remake that was let expire on 18 Dec."""
    def utc(text):
        return datetime.fromisoformat(text + "+00:00")
    real = _order(bench)
    october = [{"name": "kailasa", "id": 1, "reel_at": utc("2026-10-24T23:04:46")},
               {"name": "damascus", "id": 2, "reel_at": utc("2026-10-27T16:07:57")},
               {"name": "gobekli", "id": 3, "reel_at": utc("2026-10-26T23:52:15")},
               {"name": "derinkuyu", "id": 4, "reel_at": utc("2026-10-29T23:10:54")},
               {"name": "antikythera", "id": 5, "reel_at": utc("2026-10-31T16:09:12")}]
    dec18 = [{"name": "lycurgus", "id": 0, "reel_at": at("2026-12-17 18:01")},
             {"name": "gol_gumbaz", "id": 1, "reel_at": at("2026-12-19 18:01")},
             {"name": "richat", "id": 2, "reel_at": at("2026-12-20 11:01")},
             {"name": "voynich", "id": 3, "reel_at": at("2026-12-21 18:01")}]
    today = [{"name": e["run"], "id": n, "reel_at": e["reel"][1] + (timedelta(minutes=1) if e["reel"][0] == "booked"
                                                                    else timedelta(0))} for n, e in enumerate(TODAY)]
    five = [{"name": "lycurgus", "id": -1, "reel_at": at("2026-12-17 18:01")}] + today
    runs = {"oct_nov": (october, utc("2026-10-25T00:00:00"), utc("2026-11-12T00:00:00")),
            "dec18": (dec18, DEC18_NOW, at("2027-01-02 00:00")),
            "today_plus_the_remake": (five, TODAY_NOW, at("2027-01-02 00:00"))}
    out = {}
    for name, (cars, start, end) in runs.items():
        got = model(bench, cars, real, start, end)
        out[name] = {"posted": sum(1 for s in got.values() if s), "of": len(cars),
                     "slots": {n: abt(s) for n, s in got.items()}}
    # the model is the slot loop: on the fixture it gives what the real loop posts
    db, ids = bench.build("replay-check", TODAY, TODAY_NOW)
    posted = bench.daemon(bench.coordinator(db), ids, TODAY, TODAY_NOW, at("2027-01-02 23:00"))
    modelled = model(bench, today, real, TODAY_NOW, at("2027-01-02 23:00"))
    out["model_equals_the_slot_loop_on_the_fixture"] = modelled == posted
    return out


def part_screens(bench):
    """Every changed screen, reply and notice, rendered from the fixture (and from the fixture with two more
    episodes, where a carousel has no slot). Written to <work folder>/screens.txt."""
    pv = bench.pv
    lines = []

    def show(title, text, buttons=None):
        lines.append("=" * 8 + " " + title)
        lines.append(str(text))
        if buttons:
            lines.append("[buttons] " + " | ".join(b["text"] for row in buttons for b in row))
        lines.append("")

    db, ids = bench.build("screens", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    from src.posting_page import panel
    show("Posting (fixture)", *panel(db))
    for name, one in ids.items():
        show(f"Episode screen: {name} (fixture)", *pv.posting_episode(db, one["run_id"]))
    for week in (0, 1):
        show(f"Slots, week {week} (fixture)", *pv.slots_screen(db, week, TODAY_NOW))
    status = bench.control.status_text(db, None)
    show("Status, upcoming posts (fixture)", "\n".join(x for x in status.splitlines() if "◦" in x or "Upcoming" in x))
    for name, one in ids.items():
        show(f"Approval receipt, carousel line: {name} (fixture)", bench.receipt(coord, db, one, TODAY_NOW))
    coord._post_carousel_if_due(TODAY_NOW)
    show("Notices on the first pass (fixture)", "\n\n".join(n[1] for n in coord.said) or "(none)")
    for name in ("gol_gumbaz", "voynich", "colossi"):
        db, ids = bench.build("screens-postnow", TODAY, TODAY_NOW)
        show(f"Post now reply: {name} (fixture)", bench.coordinator(db).post_now(ids[name]["run_id"]))
    db, ids = bench.build("screens-redraw", TODAY, TODAY_NOW)
    coord = bench.coordinator(db)
    db.update_scheduled_post(ids["richat"]["car"], "failed", detail={"held": True, "error": "held at its slot: x"})
    show("Redraw question: richat (fixture, its carousel held)",
         *pv.confirm_action(db, "carredraw", str(ids["richat"]["car"])))
    show("Redraw reply: richat (fixture, its carousel held)", coord.redraw_carousel(ids["richat"]["car"]))

    # one more episode than slots
    def more(name, until=None):
        db, ids = bench.build(name, MORE, TODAY_NOW)
        coord = bench.coordinator(db)
        coord._post_carousel_if_due(TODAY_NOW)
        if until:
            bench.daemon(coord, ids, MORE, TODAY_NOW + timedelta(minutes=1), until)
        return db, ids, coord

    db, ids = bench.build("screens-more", MORE, TODAY_NOW)
    coord = bench.coordinator(db)
    plan, out = bench.plan(db, ids, TODAY_NOW)
    left = [n for n, s in plan.items() if s is None]
    show("Plan (fixture + two episodes)", json.dumps({n: abt(s) for n, s in plan.items()}, indent=1))
    show("Posting (fixture + two episodes)", *panel(db))
    show("Slots, week 1 (fixture + two episodes)", *pv.slots_screen(db, 1, TODAY_NOW))
    for name in left:
        show(f"Approval receipt, carousel line: {name} (fixture + two episodes)",
             bench.receipt(coord, db, ids[name], TODAY_NOW))
        show(f"Episode screen: {name} (fixture + two episodes, its Reel booked)",
             *pv.posting_episode(db, ids[name]["run_id"]))
    coord._post_carousel_if_due(TODAY_NOW)
    for when, text, buttons, group in coord.said:
        show(f"Notice on the first pass, group {group} (fixture + two episodes)", text, buttons)
    # once its Reel has posted (Fri 25 Dec 18:01 ABT): the notice with its actions, and what they answer
    posted_at = at("2026-12-25 19:00")
    for name in left[:1]:
        db2, ids2, coord2 = more("screens-posted", posted_at)
        for when, text, buttons, group in [n for n in bench.needs(coord2, ids2[name]) if n[0] > TODAY_NOW]:
            show(f"Notice once its Reel has posted, {abt(when)} ABT, group {group}: {name}", text, buttons)
        show(f"Episode screen: {name} (its Reel posted)", *pv.posting_episode(db2, ids2[name]["run_id"]))
        show(f"Post anyway question: {name}", *pv.confirm_action(db2, "carspace", str(ids2[name]["car"])))
        said = len(coord2.said)
        show(f"Post anyway reply: {name}", coord2.post_carousel_anyway(ids2[name]["car"]))
        coord2._post_carousel_if_due(posted_at + timedelta(minutes=30))
        for when, text, buttons, group in coord2.said[said:]:
            show(f"Notice on the pass after Post anyway, group {group}", text, buttons)
        db3, ids3, coord3 = more("screens-expire", posted_at)
        show(f"Let it expire reply: {name}", coord3.expire_spaced_carousel(ids3[name]["car"]))
        post = bench.carousel(db3, ids3[name])
        show(f"Posting line after Let it expire: {name}", pv.status_words(db3, post))
        show(f"Stored reason after Let it expire: {name}", post["detail"].get("reason"))
    said = len(coord.said)
    bench.daemon(coord, ids, MORE, TODAY_NOW + timedelta(minutes=1), at("2027-01-09 23:00"), every=120)
    show("Every notice from the second pass to 9 Jan, nothing tapped (fixture + two episodes)",
         "\n\n".join(f"[{abt(n[0])} ABT, group {n[3]}]\n{n[1]}" for n in coord.said[said:]) or "(none)")
    for name, one in ids.items():
        post = bench.carousel(db, one)
        if post["status"] == "expired":
            show(f"Posting line once expired: {name}", pv.status_words(db, post))
            show(f"Stored reason: {name}", post["detail"].get("reason"))

    # four carousels, three slots: the load line
    db, ids = bench.build("screens-dec18", DEC18, DEC18_NOW)
    show("Posting (18 Dec state: four carousels, three slots)", *panel(db))
    show("Slots, week 0 (18 Dec state)", *pv.slots_screen(db, 0, DEC18_NOW))
    (bench.work / "screens.txt").write_bytes("\n".join(lines).encode("utf-8"))
    return {"written": "screens.txt", "sections": sum(1 for x in lines if x.startswith("=" * 8))}


PARTS = {"today": part_today, "consumers": part_consumers, "booking": part_booking, "deadline": part_deadline,
         "capacity": part_capacity, "replay": part_replay, "screens": part_screens}


def main_cli():
    import logging
    import os
    import socket
    root, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    parts = sys.argv[3:] or list(PARTS)
    sys.dont_write_bytecode = True
    os.environ["RELIC_IGNORE_ENV_FILE"] = str(root / ".env")
    sys.path.insert(0, str(root))
    os.chdir(root)

    def no_network(*args, **kwargs):
        raise OSError("rc86 measure: no network")
    socket.socket.connect = no_network
    socket.create_connection = no_network
    logging.disable(logging.CRITICAL)
    work.mkdir(parents=True, exist_ok=True)
    bench = Bench(work)
    out = {}
    try:
        for name in parts:
            out[name] = PARTS[name](bench)
    finally:
        bench.close()
    sys.stdout.buffer.write(json.dumps(out, indent=2, sort_keys=True, default=str).encode("utf-8") + b"\n")


if __name__ == "__main__":
    main_cli()
