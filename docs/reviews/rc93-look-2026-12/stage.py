"""A made-up channel for the pictures and probes of step F: twenty invented topics, runs, bookings and a disk, on a blank
database in a folder of its own. Nothing here is a real record; Telegram is the stand-in of docs/reviews/rc93-review.

    stage = Stage(root, folder, live=True)
"""
import json
import logging
import pathlib
import sys
import time
from datetime import UTC, datetime, timedelta

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "rc93-review-2026-12"))
from chat import OPERATOR, Bench, Chat, use  # noqa: E402,F401

NAMES = ["Old Harbour Lighthouse", "The Clock of the Three Rivers", "Moon Gate Bridge", "Salt Road Caravan Inn",
         "The Glass Pyramid of Lake Orin: How Sand Became Light", "Hill of the Sleeping Lions", "Copper Bell of Varn",
         "The Underground Mills of Tessa", "Painted Cave of Loma", "The Floating Granary",
         "The Extraordinary Astronomical Observatory and Water Theatre of the Northern Kings: A Riddle in Stone",
         "Star Wall", "The Weavers' Tower", "Red Canal", "The Ice Cellar of Port Amsel", "Library of Shells",
         "Bridge of Nine Arches", "The Walking Statues", "Sun Dial Square", "The Silent Organ"]


def bank(folder):
    out = [{"id": f"{n:02d}_topic", "title": t, "category": "engineering", "sub_theme": f"theme{n % 5}",
            "location": {"name": t.split(":")[0]}, "sources": [], "status": "queued"} for n, t in enumerate(NAMES, 1)]
    path = folder / "bank.json"
    path.write_text(json.dumps({"topics": out}), encoding="utf-8", newline="\n")
    return path


class Stage:
    def __init__(self, folder, live=True, daily=True, topics=20):
        from src import accounts, asset_pipeline, config, control, storage, topic_intake
        from src.bot_identity import DEVELOPMENT_BOT_ID, PRODUCTION_BOT_ID
        from src.db import PipelineDatabase

        logging.disable(logging.WARNING)
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.live = folder, live
        for name in ("OUTPUT_DIR", "ASSETS_DIR", "DATA_DIR"):
            setattr(config, name, folder / name.lower())
            (folder / name.lower()).mkdir(exist_ok=True)
        config.TELEGRAM_BOT_TOKEN = f"{PRODUCTION_BOT_ID if live else DEVELOPMENT_BOT_ID}:made-up"
        config.BACKUP_ENVIRONMENT = "production" if live else "development"
        config.YOUTUBE_SHORTS, config.POST_TIMEZONE, config.TIMEZONE_LABEL = True, "America/New_York", "ABT"
        PipelineDatabase(folder / "stage.db", topic_bank_file=bank(folder))
        self.chat = Chat()
        self.bench = Bench(folder / "stage.db", self.chat, PRODUCTION_BOT_ID if live else DEVELOPMENT_BOT_ID,
                           assets=config.ASSETS_DIR)
        self.db, self.bot = self.bench.db, self.bench.bot
        with self.db._conn() as c:
            c.execute("DELETE FROM topics WHERE rowid > ?", (topics,))
        self.db.set_setting(control.RUNS_DRY_KEY, "false" if live else "true")
        self.db.set_setting("layout-migrated", "1")
        if daily:
            self.db.set_setting("daemon_schedule", json.dumps({"time": "23:58", "timezone": config.TIMEZONE}))
        self.bot.next_run_func = lambda: None
        # the pictures and facts of the made-up topics: (what they wait for, usable pictures, facts, decided by you)
        self.sets = {}
        topic_intake.pictures = lambda tid, assets=None: self._seen(tid)
        topic_intake._record = lambda tid, assets=None: self._record(tid)
        topic_intake.sheet_on_file = lambda t: {"facts": [{"evidence": []}] * self.sets.get(t["id"], (0, 0, 0, 0))[2]}
        from src import topic_subject
        topic_subject.off_subject = lambda *a, **k: False
        control.render_blocker = lambda *a, **k: ""
        asset_pipeline.pool_readiness = lambda *a, **k: {}
        self.disk = (248.0, 1000.0)
        storage._measured = lambda: self.disk
        accounts.cached = lambda db: self.accounts
        self.accounts = {"upload_post": {"connected": ["instagram", "facebook", "youtube"]}, "problems": []}
        from src import publisher
        publisher.attempted_platforms = lambda *a, **k: ["instagram", "facebook", "youtube-short"]
        control.quota_lines = lambda q: []

    def _seen(self, tid):
        from src import topic_intake as ti
        kind, have, _, _ = self.sets.get(tid, (ti.UNMEASURED, 0, 0, False))
        ready = kind in (ti.IN, ti.FACTS)
        return ti.Intake(ti.IN if ready else kind, have, 9, "" if ready else ti.KINDS[kind].capitalize())

    def _record(self, tid):
        yours = self.sets.get(tid, (0, 0, 0, False))[3]
        return {"images": [], "reviewed": True, **({"reviewed_by": "operator"} if yours else {}),
                "pool_search_complete_at": ""}

    def give(self, ready=3, facts=4, short=6, yours=1):
        """So many topics are ready, lack facts, lack pictures, wait for your look; the others were never looked for."""
        from src import control
        from src import topic_intake as ti
        ids = [t["id"] for t in self.db.list_all_topics()]
        kinds = [(ti.IN, 12, 7, False)] * ready + [(ti.FACTS, 11, 2, False)] * facts + [(ti.SHORT, 4, 0, False)] * short \
            + [(ti.APPROVE, 9, 0, True)] * yours
        self.sets = dict(zip(ids, kinds, strict=False))
        control._READY_CACHE.clear()

    def run(self, n, status="pending_approval", hours=2.0, error="", step=None):
        """A run of topic `n`, made so many hours ago."""
        topic = self.db.list_all_topics()[n - 1]
        run_id = f"run_stage_{n}_{len(self.db.list_recent_runs(200))}"
        self.db.start_run(run_id, topic["id"]) if hasattr(self.db, "start_run") else self.db.create_run(run_id, topic["id"])
        self.db.update_run(run_id, status, error=error or None, script_payload={"title": topic["title"]})
        at = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        with self.db._conn() as c:
            c.execute("UPDATE runs SET created_at=? WHERE run_id=?", (at, run_id))
        self.db.set_setting("run_mode:" + run_id, "live" if self.live else "dry_run")
        if status == "pending_approval":
            self.db.record_topic_status(topic["id"], "in_production", run_id=run_id)
            self.db.record_approval(run_id, topic["id"], 1)
            with self.db._conn() as c:
                c.execute("UPDATE approvals SET telegram_message_id=1, expires_at=? WHERE run_id=?",
                          (time.time() + 9 * 3600, run_id))
        elif status == "producing":
            import os
            self.db.record_topic_status(topic["id"], "in_production", run_id=run_id)
            step = step or 3
            self.db.set_active_progress(run_id, topic["title"].split(":")[0], step, 5, "Drawing the map", 0,
                                        start_time=time.time() - 1500)
            self.db.set_setting("worker_pid", str(os.getpid()))
        elif status == "failed":
            from src import notifications as notes
            notes.post(self.db, notes.NEEDS, "fail:" + run_id, "Production failed", error + "\nNothing was posted. Re-render goes "
                       "on from there, keeping its script and voice.", emoji="❌", subject=self.db.run_name(run_id), run=run_id,
                       actions=[{"text": "Re-render", "callback_data": f"rerender:{self.db.run_key(run_id)}"},
                                {"text": "Details", "callback_data": f"chist:{self.db.run_key(run_id)}"}])
        elif status in ("published", "scheduled"):
            self.db.record_topic_status(topic["id"], status, run_id=run_id)
        return run_id

    def book(self, run_id, kind="reel", days=1, hour=11, status="pending", detail=None):
        from src import post_schedule
        day = datetime.now(post_schedule.tz()).date() + timedelta(days=days)
        at = datetime.combine(day, datetime.min.time().replace(hour=hour + 1), post_schedule.tz())
        pid = self.db.add_scheduled_post(run_id, kind, at.astimezone(UTC).isoformat() if status != "waiting" else None, [])
        with self.db._conn() as c:
            c.execute("UPDATE scheduled_posts SET status=? WHERE id=?", (status, pid))
            if detail:
                c.execute("UPDATE scheduled_posts SET detail_json=? WHERE id=?", (json.dumps(detail), pid))
        return pid

    def page(self, command="cdash", args=""):
        """A page as its tap draws it, with its row home."""
        from src import control
        from src.telegram_ui import SCREENS, parent_of, with_nav
        if command == "cdash":
            return control.dashboard_text_and_buttons(self.db, None, self.bench.handler and None or __import__(
                "src.config", fromlist=["x"]).ASSETS_DIR)
        reply = self.bench.handler(command, args)
        text, rows = reply if isinstance(reply, tuple) else (reply, [])
        return text, with_nav(rows, parent_of(f"{command}:")) if command in SCREENS else rows

    def message(self, text, rows):
        """The page as Telegram receives it: its first line, its rows as the bot arranges them."""
        from src.telegram_bot import format_responsive_keyboard
        data = self.bot._with_first_line("sendMessage", {"text": text, "parse_mode": "HTML"})
        return {**data, "reply_markup": json.dumps({"inline_keyboard": format_responsive_keyboard(rows)})}

    def pinned(self):
        """The pinned card after a round of the conditions."""
        from src import notice_conditions, notifications
        notice_conditions.sync(self.db)
        text, rows = notifications.render(self.db, run_key=self.db.run_key, tag=self.bot.layout._tag())
        return {"text": text, "reply_markup": json.dumps({"inline_keyboard": rows})}
