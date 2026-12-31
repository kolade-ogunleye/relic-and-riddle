"""Today's video, and whether everything is in order (rc92): one answer for Home, Status and the pinned card.

"Today" is the operator's day. A day has its video once a run of today reached your review or went on from there. When
there is none, the reason is the one already on record: everything is paused, the run that stopped, or the start that
did not happen, as Jobs lists it (main.not_started). A process with no daily run (the test bot) misses nothing."""
from __future__ import annotations

import html
import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config

SCHEDULE_KEY = "daemon_schedule"   # the daily run's time (main.DAEMON_SCHEDULE_KEY); empty on a bot with none
START_GRACE = timedelta(minutes=10)   # a daily run may take this long to show
# At most, from a daily start to its run's record: the checks, the pictures, and a wait for a busy Commons (35 min)
PREPARING = timedelta(hours=2)
MADE = {"approved": "was approved", "scheduled": "was approved and booked", "publishing": "is being posted",
        "published": "went out", "simulated": "was approved; nothing is posted on a dry run",
        "unbooked": "was approved; its booking was cancelled",
        "publish_unknown": "was sent; look at Posting whether it went out", "rejected": "was made and you rejected it",
        "regenerate": "was made; you asked for a new version", "timeout": "was made; its review ran out of time"}
MAKING = ("producing", "pending", "started")
STOPPED = ("failed", "timed_out", "cancelled")


STARTED_KEY = "daily-run-started"   # {"due": its time, "at": when it really started}: a run that waited starts later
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


def wait(db, due: datetime | None, *, connection=None) -> None:
    """Keeps the daily run that waits, also over a restart; None: none waits."""
    db.set_setting(WAITS_KEY, due.isoformat() if due else "",
                   **({"connection": connection} if connection is not None else {}))


def started(db, due: datetime | None, now: float, *, connection=None) -> None:
    """The daily run of `due` starts now: until it has a run on record, this is all that tells of it."""
    if due:
        db.set_setting(STARTED_KEY, json.dumps({"due": due.isoformat(), "at": now}),
                       **({"connection": connection} if connection is not None else {}))


def _started_at(db, due: datetime) -> float:
    """When the daily run of `due` really started; its own time when nothing else is on record."""
    try:
        start = json.loads(db.get_setting(STARTED_KEY) or "{}")
        return float(start["at"]) if datetime.fromisoformat(start["due"]) == due else due.timestamp()
    except (KeyError, TypeError, ValueError):
        return due.timestamp()


def same_day(a: datetime, b: datetime) -> bool:
    from .local_time import local   # the operator's days, in whatever zone a time was written
    return local(a).date() == local(b).date()


def job_title(due: datetime, now: float) -> str:
    """The name in Jobs of a daily run that did not start. One of an earlier day carries its date: it is not the reason
    why today has no video."""
    from .local_time import show
    today = show(due.timestamp(), "%Y-%m-%d") == show(now, "%Y-%m-%d")
    return "Daily run" if today else f"Daily run, {show(due.timestamp(), '%d %b')}"


def no_video(db, due: float, why: str, now: float) -> tuple[str, str]:
    """(text, matter) of "No video today", by the day it is about. One message holds this matter: what it says of
    another day is kept in the new words while it has not rung, or when that day is the later one."""
    from .local_time import local, show
    from .notifications import open_item
    days = (local(now).date() - local(due).date()).days
    day = "today" if days <= 0 else "yesterday" if days == 1 else f"on {show(due, '%A %d %b')}"
    matter = show(due, "%Y-%m-%d")
    text = f"⛔ <b>No video {day}</b>\n\n{html.escape(why)}"
    before = open_item(db, "no-video")
    other = str((before or {}).get("matter") or "")
    if before and other != matter and (before.get("push_pending") or other > matter):
        text += f"\n\n{html.escape(before['title'])}: {before['body']}"
    return text, matter


def start_until(db, due: datetime) -> datetime:
    """How late a daily run may start and still make its slot: the slot it was for (the first free one after a run of
    full length) or the end of its day, less a run of full length."""
    from . import cadence, config, post_schedule
    from .publishable import promised
    length = timedelta(seconds=config.run_deadline_limits()[0])
    taken = cadence.taken(db, db.list_scheduled_posts(("pending",)) + promised(db))
    slot = post_schedule.next_reel_slot(due + length, taken)
    end = (due + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(due, min(slot, end) - length)


def making(db, due: datetime) -> bool:
    """Whether a run of this daily run's day is being made."""
    start = due.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return any(r["status"] in MAKING for r in runs_since(db, start))


def began_since(db, at: float) -> bool:
    """Whether a run was begun since `at` (its daily run, or one you started)."""
    return bool(runs_since(db, at))


def _enough(db, at: float) -> int:
    """How many finished videos were ahead when that day's run was left out for it (autopilot.rests), else 0."""
    from .autopilot import day
    try:
        return int(day(db, datetime.fromtimestamp(at, UTC)).get("full") or 0)
    except (AttributeError, TypeError, ValueError, sqlite3.Error):
        return 0


def made_on(db, due: datetime) -> bool:
    """Whether the day of this daily run has its video: a run of that day reached your review, or went on from there."""
    from .local_time import local
    day = local(due.timestamp()).date()
    start = local(due.timestamp()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return any(r["status"] == "pending_approval" or r["status"] in MADE for r in runs_since(db, start)
               if local(_began(r)).date() == day)


def missed_start(db, since: float, until: float) -> datetime | None:
    """The last daily run that got lost while the bot was off (`since` to `until`), or None. Lost: it was due with the
    bot off, or it really started shortly before the bot went off, and there is neither a run begun since nor a start on
    record that was refused (each of those has its own message), nor another video of that day, nor does this day's run
    still wait for its turn."""
    due = due_time(db, until)
    if due and due.timestamp() > until:
        due -= timedelta(days=1)
    if due is None:
        return None
    waits, at = waiting(db), _started_at(db, due)
    if (at <= since - PREPARING.total_seconds() or (waits and same_day(waits, due)) or began_since(db, at - 0.001)
            or refused_since(db, at - 0.001, due) or made_on(db, due) or _enough(db, due.timestamp())):
        return None
    return due


def _began(run: dict[str, Any]) -> float:
    if "attempt_at" in run:
        return run["attempt_at"]
    return datetime.fromisoformat(str(run["created_at"])).timestamp()


def runs_since(db, day_start: float, *, previews: bool = False) -> list[dict[str, Any]]:
    """Reels made or resumed since, newest first. One entry per run."""
    from .autopilot import attempts_since
    out = attempts_since(db, day_start, previews=previews)
    seen = {r["run_id"] for r in out}
    for run in db.list_recent_runs(limit=20):   # newest first
        try:
            made = datetime.fromisoformat(str(run["created_at"])).timestamp()
        except (TypeError, ValueError):
            continue
        if made >= day_start and run.get("content_format") != config.LONG_RUN and run.get("run_id") not in seen:
            out.append(run)
    return sorted(out, key=_began, reverse=True)


def refused_since(db, day_start: float, due: datetime | None = None) -> str:
    """Why the day's last start did not happen, as Jobs lists it, in short; "" when nothing is on record. `due`: that
    daily run's own refusal, listed on its day or, by its date, later (job_title)."""
    from .operator_jobs import NOT_STARTED
    with db._conn() as conn:   # rc103: only these; 40 openings of a page put the day's reason out of reach
        rows = conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%' AND json_valid(value) AND "
                            "json_extract(value, '$.state') = ? ORDER BY updated_at DESC", (NOT_STARTED,)).fetchall()
    for row in rows:
        try:
            job = json.loads(row[0])
            at = datetime.fromisoformat(str(job["updated_at"])).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        # the daily run's own start, or one with no topic named: a Render of one topic that was refused is not the day's
        title = job.get("title")
        its_own = title == "Daily run" if due is None else title == job_title(due, at)
        if at >= day_start and (its_own or title == "Run"):
            return plain_reason(str(job.get("error_detail") or ""))
    return ""


PAUSED_THEN = ("Production is paused", "Everything was paused")   # a start the pause refused (the first: before rc103)
WAS_PAUSED = "Everything was paused when it was due."
MAKING_WAS_PAUSED = "Making was paused when it was due."


def rested(db) -> str:
    """The day whose run was left out for the finished videos ahead: how many are ahead now, never then."""
    from . import stock
    most = stock.target(db)
    ahead = stock.count(db) if most else 0
    if most and ahead >= most:
        return f"Today's run rests: {ahead} finished videos are ahead"
    return "Today's daily run rested: enough finished videos were ahead then"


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
    from .control import MAKING_HELD, is_paused, making_paused
    from .local_time import local, show
    now = time.time() if now is None else now
    day_start = local(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    runs = runs_since(db, day_start, previews=True)

    def name(run: dict[str, Any]) -> str:
        return html.escape(db.run_name(run["run_id"]))
    from .review_state import state
    undecided = [r for r in runs if r["status"] == "pending_approval"]
    closed = [r for r in undecided if db.review_stale(r["run_id"])]   # rc103: no review waits any more
    reviews = [(r, state(db, r["run_id"])) for r in undecided if r not in closed]
    waits = next((r for r, stands in reviews if stands.yours), None)
    if waits:
        return Today(True, f"Today: {name(waits)} was made and waits for you", "✅")
    made = next((r for r in runs if r["status"] in MADE), None)
    if made:
        how = "unbooked" if made["status"] == "simulated" and db.cancelled_booking(made["run_id"]) else made["status"]
        return Today(True, f"Today: {name(made)} {MADE[how]}", "✅")
    making = next((r for r in runs if r["status"] in MAKING), None)
    if making:
        return Today(True, f"Today: {name(making)} is being made", "⏳")
    if reviews:   # it hides no other video of the day
        return Today(True, f"Today: {name(reviews[0][0])} was made, but {reviews[0][1].words}", "🚫")
    if closed:
        return Today(True, f"Today: {name(closed[0])} was made; its review closed undecided (Reviews, Older reviews)",
                     "🕘")
    due = due_time(db, now)
    from .autopilot import holds_back, latest_run
    at = datetime.fromtimestamp(now, UTC)
    automatic = latest_run(db, at, previews=True)
    stopped = automatic if automatic.get("status") in STOPPED else None
    if _enough(db, now) and not making_paused(db) and not stopped:   # a run that failed since is the day's news
        return Today(True, rested(db), "📦")
    if waiting(db) and not making_paused(db):
        return Today(True, "Today's video waits for the run that is still going", "🗓")
    if is_paused(db):
        return Today(False, "<b>No video today.</b> Everything is paused.", "⏸", "Everything is paused.")
    if making_paused(db):
        return Today(False, MAKING_HELD, "⏸", MAKING_HELD)
    if stopped:
        how = "was cancelled" if stopped["status"] == "cancelled" else "stopped before it was finished"
        why = f"{db.run_name(stopped['run_id'])} {how}."
    else:
        why = refused_since(db, day_start)
        why = WAS_PAUSED if why.startswith(PAUSED_THEN) else why
        if why.startswith("Making was paused"):
            why = MAKING_WAS_PAUSED
    if not stopped and why != MAKING_WAS_PAUSED and due and now < (due + START_GRACE).timestamp():
        return Today(True, f"Today's video starts at {html.escape(show(due.timestamp(), '%H:%M %Z'))}", "🗓")
    waiting_for = holds_back(db, at)
    if not why and waiting_for:
        why = f"No run starts by itself now because {waiting_for}."
    if not due and not why:
        return Today(True, "Today: no video yet; this bot makes one only when you ask", "🗓")
    if due and not why:
        why = f"It was due at {show(due.timestamp(), '%H:%M %Z')} and did not start."
    more = waiting_for if stopped or why == WAS_PAUSED else ""
    if more:   # rc103: why the bot starts no other run by itself
        more = f" No other run starts by itself now: {html.escape(more)}."
    return Today(False, f"<b>No video today.</b> {html.escape(why)}{more}", "⛔", why)


def line(db, now: float | None = None) -> str:
    """The line Home and Status show; "" when the records cannot be read."""
    try:
        said = video(db, now)
    except (sqlite3.Error, AttributeError, KeyError, TypeError, ValueError):
        return ""
    return f"{said.icon} {said.line}"


def not_in_order(db, now: float | None = None) -> str:
    """Why nothing may say "all in order" now: everything is paused, or today has no video. "" when neither is so."""
    from .control import MAKING_HELD, is_paused, making_paused
    try:
        if is_paused(db):
            return "⏸ <b>Paused.</b> Nothing is made or posted."
        if making_paused(db):
            return "⏸ " + MAKING_HELD
        said = video(db, now)
    except (sqlite3.Error, AttributeError, KeyError, TypeError, ValueError):
        return "⚠️ Today's video could not be looked up."
    return "" if said.ok else f"{said.icon} {said.line}"
