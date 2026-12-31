"""☀️ The day in one message (rc98): what was made since yesterday, what waits for you, what is stuck and what the bot
does about it, and what comes next. Read from the records alone, no model; written anew each day at the heartbeat's
time in place of the last one, silently. A stop of the runs rings by its own message (autopilot.say_stopped)."""
from __future__ import annotations

import html
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import autopilot, config, recovery

log = logging.getLogger(__name__)

KEY = "daily-message"   # and when it was last sent
SHOWN = 4   # lines of each part; the page its button opens has them all
BEGUN_WITHIN = timedelta(hours=48)   # a run that began longer ago is no news, whatever became of it since
STUCK_DAYS = 7   # a topic that is yours to decide on is named this long, then Queue alone has it
ENDED = {"pending_approval": "waits for you", "approved": "approved", "scheduled": "booked", "publishing": "going out",
         "published": "went out", "publish_unknown": "sent; look at Posting", "rejected": "you rejected it",
         "regenerate": "you asked for a new version", "timeout": "its review ran out of time",
         "simulated": "a test", "unbooked": "approved, its booking was cancelled",
         "closed": "its review closed undecided", "cancelled": "you cancelled it", "producing": "being made",
         "waiting_research": "waited for Wikipedia"}
CAUSES = {recovery.PROVIDER: "a service was out", recovery.PICTURES: "its pictures did not suffice",
          recovery.FACTS: "too few facts", recovery.CRASH: "the run crashed or ran out of time",
          recovery.SCRIPT: "it did not pass its checks"}


def _part(title: str, lines: list[str]) -> list[str]:
    more = len(lines) - SHOWN
    return [f"<b>{title}</b>", *(f"• {line}" for line in lines[:SHOWN])] + (
        [f"<i>and {more} more</i>"] if more > 0 else [])


def _name(db: Any, topic_id: str) -> str:
    from .db import short_title
    topic = db.get_topic_by_id(topic_id) or {}
    return html.escape(short_title(str(topic.get("title") or topic_id)))


def made(db: Any, now: datetime, since: datetime | None = None) -> list[str]:
    """What became of the runs since the last message, the newest first (a run still being made at 08:00 is told the
    next day); several failures of one topic are one line."""
    from_, out, seen = since or now - timedelta(days=1), [], set()
    for run in db.list_recent_runs(limit=40):
        begun, last = recovery._at(run.get("created_at")), recovery._at(run.get("updated_at"))
        if run.get("content_format") == config.LONG_RUN or not begun or not last or last < from_ or (
                now - begun > BEGUN_WITHIN):
            continue
        tid, status = str(run.get("topic_id") or ""), str(run.get("status"))
        if (tid, status) in seen:
            continue
        seen.add((tid, status))
        if status in ("failed", "timed_out"):
            said = "stopped: " + CAUSES[recovery.cause_of(db, db.get_run(run["run_id"]) or run)]
        else:
            from .review_state import state
            if status == "pending_approval" and db.review_stale(run["run_id"]):   # rc103: no review waits any more
                status = "closed"
            elif status == "simulated" and db.cancelled_booking(run["run_id"]):
                status = "unbooked"
            stands = state(db, run["run_id"]) if status == "pending_approval" else None
            said = ENDED.get(status, status.replace("_", " ")) if stands is None or stands.yours else (
                f"can't be approved: {stands.words}")
        out.append(f"{'❌' if status in ('failed', 'timed_out') else '🎬'} {_name(db, tid)}: {said}")
    return out


def waits(db: Any) -> list[str]:
    """The videos that are yours to decide on (review_state), as every other screen counts them."""
    from .review_state import yours
    return [_name(db, str((db.get_run(run) or {}).get("topic_id") or "")) for run in yours(db)]


def stuck(db: Any, now: datetime) -> list[str]:
    """What does not go on, each with what the bot does about it; those it leaves to you first."""
    yours, own = [], []
    for tid, row in recovery.records(db).items():
        if row["state"] == recovery.BACK and (row["cause"] != recovery.PICTURES or recovery._ready(tid)):
            continue   # rc103: one whose pictures are ready is in the queue like any other
        said = recovery.words(db, tid, row)
        at = recovery._at(row.get("at"))
        if not said and at and now - at > timedelta(days=STUCK_DAYS):
            continue
        line = f"{_name(db, tid)}: {CAUSES[row['cause']]}. "
        (own if said else yours).append(line + (said or "Set aside after several tries: yours, on Queue."))
    out = yours + own
    if stop := autopilot.stopped(db, now):
        why = html.escape(stop["why"], quote=False)
        out.insert(0, f"Only the daily run starts. {why} A finished video, the next version or "
                      "your tap ends this.")
    elif why := autopilot.uncapped(db):
        out.insert(0, f"Only the daily run starts by itself: {html.escape(why)}.")
    return out


def _unseen(db: Any) -> str:
    """The topics no picture shows the question of (rc97): never made by itself, so each day says that they wait."""
    from .topic_intake import MISSED, pictures
    names = [_name(db, t["id"]) for t in db.list_all_topics() if t.get("status") == "queued"
             and pictures(t["id"]).kind == MISSED]
    if not names:
        return ""
    more = f" and {len(names) - 1} more" if len(names) > 1 else ""
    return f"🖼 {names[0]}{more}: no picture yet of what it asks about, so it is not made by itself"


def _next(db: Any, now: datetime) -> list[str]:
    from .cadence import ready_topics, spaced_topics
    from .home_page import posts
    month = now.astimezone(UTC).strftime("%Y-%m")
    with db._conn() as conn:
        spent = sum(conn.execute(f"SELECT COALESCE(SUM(cost_usd), 0) FROM {table} WHERE substr(created_at, 1, 7) = ?",
                                 (month,)).fetchone()[0] for table in ("llm_usage", "media_usage"))
    yesterday = autopilot.day_spend(db, now - timedelta(days=1)) - autopilot.day_spend(db, now)
    apart = spaced_topics(db)   # rc103: Home and Queue count what can be made now
    ready = max(0, ready_topics(db)[0] - apart)
    from .rehearsal import line as rehearsed
    from .stock import line as stock_line
    unseen = "\n".join(x for x in (stock_line(db), rehearsed(db), _unseen(db)) if x)
    return [*posts(db), *([unseen] if unseen else []), f"📋 {ready} topic{'' if ready == 1 else 's'} ready to be made"
            + (f", {apart} more wait{'s' if apart == 1 else ''} for a clear day" if apart else ""),
            f"💵 ${yesterday:.2f} yesterday, ${spent:.2f} this month"]


def text(db: Any, now: datetime | None = None, since: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    from .control import MAKING_HELD, is_paused, making_paused
    from .local_time import show
    lines = [f"☀️ <b>{show(now.timestamp(), '%A %d %b')}</b>"]
    if is_paused(db):
        lines += ["", "⏸ Everything is paused."]
    elif making_paused(db):
        lines += ["", "⏸ " + MAKING_HELD]
    lines += ["", *_part("Made since yesterday", made(db, now, since) or ["nothing"])]
    open_ = waits(db)
    lines += ["", *_part(f"Waits for you: {len(open_)}", open_)] if open_ else ["", "<b>Waits for you:</b> nothing"]
    if held := stuck(db, now):
        lines += ["", *_part("Stuck", held)]
    return "\n".join([*lines, "", *_next(db, now)])


def send(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> bool:
    """Once a day, whatever restarts between; never in the way of the heartbeat that calls it."""
    from . import notifications
    now = now or datetime.now(UTC)
    if not autopilot.active(db):
        return False
    last = recovery._at(db.get_setting(KEY))
    if last and last >= autopilot._midnight(now):
        return False
    try:
        said = text(db, now, last)
        buttons = ([{"text": "🎬 Reviews", "callback_data": "creviews:"}] if waits(db) else []) + [
            {"text": "📋 Queue", "callback_data": "qrefresh:"}, {"text": "📊 Status", "callback_data": "cstat:"}]
        notifications.say(notify, said, group="info", section="info", key=KEY, replace=True, matter=now.isoformat(),
                          actions=buttons)
        db.set_setting(KEY, now.isoformat())
        return True
    except Exception as e:  # noqa: BLE001 - tomorrow says it
        log.exception("The day's message was not sent: %s", e)
        return False
