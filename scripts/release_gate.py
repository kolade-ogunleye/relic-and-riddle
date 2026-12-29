"""
scripts/release_gate.py
=======================
Says whether production is idle enough for the release deployer to stop it, from the database
alone (read-only). It runs from the release that is currently installed, under the deployer's own
account, which cannot read .env, so it imports nothing from src.

Busy means any of:
- a run is being made, is approved and about to publish, or is publishing;
- a run awaiting review has a decision nothing has acted on yet (or no review recorded yet);
- a YouTube Short is being uploaded or made public (src/short_upload.py): an install that rolls back by itself would
  leave it to a release that does not know it;
- a scheduled post is due within the next hour, or is booked at a time that cannot be read;
- a waiting carousel takes its slot within the next hour, or its slot is still open. The carousel plan gives that slot,
  not the booking, so the daemon keeps the plan's next one in CAROUSEL_KEY at every posting pass, before it posts.
  While no pass runs (paused, stopped, dead) no carousel posts either, so an old record holds no install once its slot
  has closed. A daemon that has just started and has not looked yet is given FIRST_LOOK to do so;
- a daemon job holds a busy lease (fact sheets, the improvement cycle, package updates); the production run's lease
  does not count while its worker only waits on a review that is still undecided;
- the daily run starts within 15 minutes or began less than 15 minutes ago.

An open review alone is idle (QF-70): it is stored in the database, the card keeps working, and the daemon resumes its
wait after the restart (main.resume_reviews); a review that waited past its window stays pending and stale. Holding
every release for as long as a review stayed open blocked installs for up to a day.

Prints one JSON object: {"idle": bool, "reasons": [...]}; exit code 0 when idle, 3 when busy,
2 when the state cannot be read (the deployer then waits, never guesses).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import List, Optional

BUSY_RUN_STATUSES = ("producing", "approved", "publishing")
PRODUCTION_LEASE = "the production run"   # main.busy_lease of the daemon's production worker
POST_HORIZON = timedelta(hours=1)
GALLERY_GRACE = timedelta(hours=3)     # a missed gallery moves to another day after this (posting_view.SLOT_GRACE)
CAROUSEL_GRACE = timedelta(hours=3)    # how long after its time a carousel slot still posts (main.MISSED_SLOT_GRACE)
FIRST_LOOK = timedelta(minutes=10)     # from the daemon's start to its first posting pass, with room
# An install takes about 8 minutes end to end (2026-10-24: 3-7 min measured), so 15 minutes keeps a release
# clear of the daily run; 45 held rc20 for half an hour before the run had even started.
BEFORE_DAILY = timedelta(minutes=15)
AFTER_DAILY = timedelta(minutes=15)
LEASE_MAX_AGE = timedelta(hours=6)  # a lease older than this belongs to a process that died
SCHEDULE_KEY = "daemon_schedule"
CAROUSEL_KEY = "carousel_next_slot"  # {"at": the plan's next carousel slot or null, "looked": when} (main.py)
LEASE_PREFIX = "busy:"


def _parse(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        when = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _placeable(when: datetime) -> bool:
    """Whether the schedule's day arithmetic can place this time (src/post_schedule.booking_time's range)."""
    try:
        when - timedelta(days=400)
        when + timedelta(days=400)
    except OverflowError:
        return False
    return True


def _daily_reason(schedule: Optional[str], now: datetime) -> Optional[str]:
    if not schedule:
        return None
    from zoneinfo import ZoneInfo
    data = json.loads(schedule)
    hour, minute = (int(x) for x in data["time"].split(":"))
    local = now.astimezone(ZoneInfo(data["timezone"]))
    for day in (-1, 0, 1):
        start = (local + timedelta(days=day)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if start - BEFORE_DAILY <= local <= start + AFTER_DAILY:
            return f"the daily run is at {data['time']} {data['timezone']}"
    return None


def _carousel_reason(own_times: list[str | None], record: str | None, started: str | None,
                     now: datetime) -> str | None:
    """Why the waiting carousels keep production busy. `own_times`: each one's due_at (null: the plan gives its slot);
    `started`: when the daemon last started."""
    if not own_times:
        return None
    try:
        plan = json.loads(record or "{}")
        at, looked = _parse(plan.get("at")), _parse(plan.get("looked"))
    except (AttributeError, TypeError, ValueError):
        at = looked = None
    for due in (at, *(_parse(t) if isinstance(t, str) else None for t in own_times)):
        if due is not None and -CAROUSEL_GRACE < due - now <= POST_HORIZON:
            return f"a carousel is due at {due.isoformat()}"
    since = _parse(started)
    if since and (looked is None or looked < since) and now - since < FIRST_LOOK:
        return "the daemon has just started and has not planned the waiting carousels yet"
    return None


def check(db_path: str, now: Optional[datetime] = None) -> List[str]:
    """The reasons production is busy (empty: idle)."""
    now = now or datetime.now(timezone.utc)
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        reasons = []
        marks = ",".join("?" * len(BUSY_RUN_STATUSES))
        for row in db.execute(f"SELECT run_id, status FROM runs WHERE status IN ({marks})", BUSY_RUN_STATUSES):
            reasons.append(f"run {row['run_id']} is {row['status']}")
        undecided = {r["run_id"] for r in db.execute(
            "SELECT r.run_id FROM runs r JOIN approvals a ON a.run_id = r.run_id "
            "WHERE r.status = 'pending_approval' AND a.decision = 'pending'")}
        for row in db.execute("SELECT run_id FROM runs WHERE status = 'pending_approval'"):
            if row["run_id"] not in undecided:   # decided and about to be acted on, or its card not recorded yet
                reasons.append(f"run {row['run_id']} has a review decision awaiting action")
        for row in db.execute("SELECT kind FROM scheduled_posts WHERE status = 'posting'"):   # QF-69b
            reasons.append(f"a {row['kind']} post is being uploaded")
        for row in db.execute("SELECT kind, due_at FROM scheduled_posts WHERE status = 'pending'"):
            due = _parse(row["due_at"]) if isinstance(row["due_at"], str) else None
            if due is not None and not _placeable(due):
                due = None   # the daemon cannot place it in a day either (src/post_schedule.booking_time)
            if due is None:   # when it posts is unknown, so it may be due now: never idle (TG-G4 review S1-5)
                reasons.append(f"a {row['kind']} post is booked at an unreadable time: fix it on Posting "
                               "with Change time or Cancel booking")
            elif due - now <= POST_HORIZON:
                reasons.append(f"a {row['kind']} post is due at {row['due_at']}")
        # A booked Facebook gallery (status "gallery", src/fb_gallery.py): busy around its time only. One long overdue
        # was left by a rollback to a release that never posts it, and holds no install.
        for row in db.execute("SELECT due_at FROM scheduled_posts WHERE status = 'gallery'"):
            due = _parse(row["due_at"]) if isinstance(row["due_at"], str) else None
            if due is not None and -GALLERY_GRACE <= due - now <= POST_HORIZON:
                reasons.append(f"a Facebook gallery is due at {row['due_at']}")
        carousels = [row["due_at"] for row in db.execute(
            "SELECT due_at FROM scheduled_posts WHERE status = 'waiting' AND kind = 'carousel'")]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'short_uploads'").fetchone():
            for row in db.execute("SELECT state, created_at, detail_json FROM short_uploads "
                                  "WHERE state IN ('sending', 'releasing')"):
                sending = row["state"] == "sending"
                since = _parse(row["created_at"] if sending else
                               json.loads(row["detail_json"] or "{}").get("release_started"))
                if since is None or now - since < LEASE_MAX_AGE:   # one that never ends does not hold installs for good
                    reasons.append(f"a YouTube Short is being {'uploaded' if sending else 'made public'}")
        settings = dict(db.execute("SELECT key, value FROM settings WHERE key = ? OR key LIKE ?",
                                   (SCHEDULE_KEY, LEASE_PREFIX + "%")).fetchall())
        for key, value in settings.items():
            if key.startswith(LEASE_PREFIX) and value:
                lease = json.loads(value)
                started = _parse(lease.get("started"))
                if key == LEASE_PREFIX + PRODUCTION_LEASE and lease.get("review") in undecided:
                    continue   # its worker only waits on that undecided review (main.review_wait_lease)
                if started and now - started < LEASE_MAX_AGE:
                    reasons.append(f"the daemon is running {key[len(LEASE_PREFIX):]}")
        noted = {row["key"]: row for row in db.execute(
            "SELECT key, value, updated_at FROM settings WHERE key IN (?, ?)", (CAROUSEL_KEY, SCHEDULE_KEY))}
        carousel = _carousel_reason(carousels, noted[CAROUSEL_KEY]["value"] if CAROUSEL_KEY in noted else None,
                                    noted[SCHEDULE_KEY]["updated_at"] if settings.get(SCHEDULE_KEY) else None, now)
        if carousel:
            reasons.append(carousel)
        daily = _daily_reason(settings.get(SCHEDULE_KEY), now)
        if daily:
            reasons.append(daily)
        return reasons
    finally:
        db.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, help="Path to the production pipeline.db")
    args = parser.parse_args(argv)
    try:
        reasons = check(args.db)
    except Exception as e:  # unreadable state is never "idle"
        print(json.dumps({"idle": False, "reasons": [f"state unreadable: {type(e).__name__}: {e}"]}))
        return 2
    print(json.dumps({"idle": not reasons, "reasons": reasons}))
    return 0 if not reasons else 3


if __name__ == "__main__":
    sys.exit(main())
