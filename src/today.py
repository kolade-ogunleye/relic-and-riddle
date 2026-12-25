"""Today's video, and whether everything is in order (rc92): one answer for Home, Status and the pinned card.

"Today" is the operator's day. A day has its video once a run of today reached your review or went on from there. When
there is none, the reason is the one already on record: everything is paused, the run that stopped, or the start that
did not happen, as Jobs lists it (main.not_started). A process with no daily run (the test bot) misses nothing."""
from __future__ import annotations

import html
import json
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEDULE_KEY = "daemon_schedule"   # the daily run's time (main.DAEMON_SCHEDULE_KEY); empty on a bot with none
START_GRACE = timedelta(minutes=10)   # a daily run may take this long to show
# At most, from a daily start to its run's record: the checks, the pictures, and a wait for a busy Commons (35 min)
PREPARING = timedelta(hours=2)
MADE = {"approved": "was approved", "scheduled": "was approved and booked", "publishing": "is being posted",
        "published": "went out", "simulated": "was approved; nothing is posted on a dry run",
        "publish_unknown": "was sent; look at Posting whether it went out", "rejected": "was made and you rejected it",
        "regenerate": "was made; you asked for a new version", "timeout": "was made; its review ran out of time"}
MAKING = ("producing", "pending", "started")
STOPPED = ("failed", "timed_out", "cancelled")


WAITS_KEY = "daily-run-waits"   # the daily run (its time) that waits for the run before it; an older release ignores it


class Today(NamedTuple):
    ok: bool        # nothing is missing: made, being made, not due yet, or no daily run in this process
    line: str       # one line (HTML), without its icon
    icon: str
    why: str = ""   # why there is none (plain)


def due_time(db, now: float) -> datetime | None:
    """When today's daily run is due, or None in a process with no daily run."""
    try:
        plan = json.loads(db.get_setting(SCHEDULE_KEY) or "{}")
        hour, minute = (int(x) for x in str(plan["time"]).split(":"))
        at = datetime.fromtimestamp(now, ZoneInfo(str(plan["timezone"])))
    except (KeyError, TypeError, ValueError, AttributeError, ZoneInfoNotFoundError, sqlite3.Error):
        return None
    return at.replace(hour=hour, minute=minute, second=0, microsecond=0)


def waiting(db) -> datetime | None:
    """The daily run that waits for the run still going, or None."""
    try:
        return datetime.fromisoformat(db.get_setting(WAITS_KEY) or "")
    except (TypeError, ValueError, AttributeError, sqlite3.Error):
        return None


def wait(db, due: datetime | None) -> None:
    """Keeps the daily run that waits, also over a restart; None: none waits."""
    db.set_setting(WAITS_KEY, due.isoformat() if due else "")


def start_until(db, due: datetime) -> datetime:
    """How late a daily run may start and still make its slot: the slot it was for (the first free one after a run of
    full length) or the end of its day, less a run of full length."""
    from . import config, post_schedule
    length = timedelta(seconds=config.run_deadline_limits()[0])
    slot = post_schedule.next_reel_slot(due + length, post_schedule.booked_reel_days(
        db.list_scheduled_posts(("pending",))))
    end = (due + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(due, min(slot, end) - length)


def making(db, due: datetime) -> bool:
    """Whether a run of this daily run's day is being made."""
    start = due.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return any(r["status"] in MAKING for r in runs_since(db, start))


def missed_between(db, since: float, until: float) -> datetime | None:
    """The last daily run that was due while the bot was off (`since` to `until`), or None."""
    due = due_time(db, until)
    while due and due.timestamp() > until:
        due -= timedelta(days=1)
    return due if due and due.timestamp() > since else None


def began_since(db, at: float) -> bool:
    """Whether a run was begun since `at` (its daily run, or one you started)."""
    return bool(runs_since(db, at))


def made_on(db, due: datetime) -> bool:
    """Whether the day of this daily run has its video: a run of that day reached your review, or went on from there."""
    from .local_time import local
    day = local(due.timestamp()).date()
    start = local(due.timestamp()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return any(r["status"] == "pending_approval" or r["status"] in MADE for r in runs_since(db, start)
               if local(datetime.fromisoformat(str(r["created_at"])).timestamp()).date() == day)


def missed_start(db, since: float, until: float) -> datetime | None:
    """The last daily run that got lost while the bot was off (`since` to `until`), or None. Lost: it was due with the
    bot off, or shortly before it went off, and there is neither a run begun since nor a start on record that was
    refused (each of those has its own message), nor another video of that day, nor does it still wait for its turn."""
    due = missed_between(db, since - PREPARING.total_seconds(), until)
    if due is None or waiting(db) or began_since(db, due.timestamp()) or refused_since(db, due.timestamp()) \
            or made_on(db, due):
        return None
    return due


def runs_since(db, day_start: float) -> list[dict[str, Any]]:
    """The runs made since, the newest first; a documentary is not the day's video."""
    out = []
    for run in db.list_recent_runs(limit=20):   # newest first
        try:
            made = datetime.fromisoformat(str(run["created_at"])).timestamp()
        except (TypeError, ValueError):
            continue
        if made >= day_start and run.get("content_format") != "deep-dive":
            out.append(run)
    return out


def refused_since(db, day_start: float) -> str:
    """Why the day's last start did not happen, as Jobs lists it, in short; "" when nothing is on record."""
    from .operator_jobs import NOT_STARTED
    with db._conn() as conn:
        rows = conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%' ORDER BY updated_at DESC "
                            "LIMIT 40").fetchall()
    for row in rows:
        try:
            job = json.loads(row[0])
            at = datetime.fromisoformat(str(job["updated_at"])).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        # the daily run's own start, or one with no topic named: a Render of one topic that was refused is not the day's
        if job.get("state") == NOT_STARTED and at >= day_start and job.get("title") in ("Daily run", "Run"):
            return plain_reason(str(job.get("error_detail") or ""))
    return ""


def plain_reason(text: str) -> str:
    """A recorded reason as one short sentence."""
    from .notifications import clip
    text = " ".join(text.split())
    for start in ("skipped: ", "Pre-flight health check failed; not starting a run: "):
        text = text.removeprefix(start)
    text = clip(text, 120).rstrip(".")
    return (text[:1].upper() + text[1:] + ".") if text else ""


def video(db, now: float | None = None) -> Today:
    """Today's video in one line, and why there is none."""
    from .control import is_paused
    from .local_time import local, show
    now = time.time() if now is None else now
    day_start = local(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    runs = runs_since(db, day_start)

    def name(run: dict[str, Any]) -> str:
        return html.escape(db.run_name(run["run_id"]))
    waits = next((r for r in runs if r["status"] == "pending_approval"), None)
    if waits:
        return Today(True, f"Today: {name(waits)} was made and waits for you", "✅")
    made = next((r for r in runs if r["status"] in MADE), None)
    if made:
        return Today(True, f"Today: {name(made)} {MADE[made['status']]}", "✅")
    making = next((r for r in runs if r["status"] in MAKING), None)
    if making:
        return Today(True, f"Today: {name(making)} is being made", "⏳")
    due = due_time(db, now)
    if waiting(db) and not is_paused(db):
        return Today(True, "Today's video waits for the run that is still going", "⏳")
    if is_paused(db):
        return Today(False, "<b>No video today.</b> Everything is paused.", "⏸", "Everything is paused.")
    stopped = next((r for r in runs if r["status"] in STOPPED), None)
    if stopped:
        how = "was cancelled" if stopped["status"] == "cancelled" else "stopped before it was finished"
        why = f"{db.run_name(stopped['run_id'])} {how}."
    else:
        why = refused_since(db, day_start)
    if due and now < (due + START_GRACE).timestamp():
        return Today(True, f"Today's video starts at {html.escape(show(due.timestamp(), '%H:%M %Z'))}", "🗓")
    if not due and not why:
        return Today(True, "Today: no video yet; this bot makes one only when you ask", "🗓")
    if due and not why:
        why = f"It was due at {show(due.timestamp(), '%H:%M %Z')} and did not start."
    return Today(False, f"<b>No video today.</b> {html.escape(why)}", "⛔", why)


def line(db, now: float | None = None) -> str:
    """The line Home and Status show; "" when the records cannot be read."""
    try:
        said = video(db, now)
    except (sqlite3.Error, AttributeError, KeyError, TypeError, ValueError):
        return ""
    return f"{said.icon} {said.line}"


def not_in_order(db, now: float | None = None) -> str:
    """Why nothing may say "all in order" now: everything is paused, or today has no video. "" when neither is so."""
    from .control import is_paused
    try:
        if is_paused(db):
            return "⏸ <b>Paused.</b> Nothing is made or posted."
        said = video(db, now)
    except (sqlite3.Error, AttributeError, KeyError, TypeError, ValueError):
        return "⚠️ Today's video could not be looked up."
    return "" if said.ok else f"{said.icon} {said.line}"
