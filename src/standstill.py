"""Whether the channel is about to stand still, whatever the reason (rc98): the bot handles its failures by itself and
stays silent about each one, so this asks for the outcome alone. It rings once a day, by day, while

  a Reel slot of the next AHEAD hours has no Reel booked, and
  no video has reached your review for a day, or finished videos wait and you have decided on none for UNDECIDED.

The message names the reason in plain words and has the button that helps. Asked every ten minutes while no run is being
made (main.reconcile_runs), so the day's own run has its say first; a slot at 18:00 rings on the morning before."""
from __future__ import annotations

import html
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import autopilot, recovery

log = logging.getLogger(__name__)

KEY = "standstill"   # the message, and the setting: the day it last rang
AHEAD = timedelta(hours=36)
NO_VIDEO, WAITING = timedelta(hours=24), timedelta(hours=20)   # a review younger than this has rung by itself
UNDECIDED = timedelta(hours=36)   # you decide each morning, or left one standing: that is no standstill
PAUSE_AGAIN = 3   # days: a pause is your own doing, and may be a forgotten one
SAID = ("queue-empty", "no-video", "preflight")   # messages that ring for the same day without a video
FROM, UNTIL = 8, 20   # your own hours
REASONS = {recovery.PROVIDER: "A service that the videos need does not answer",
           recovery.PICTURES: "The pictures of the topics tried do not suffice",
           recovery.FACTS: "The topics tried have too few facts", recovery.CRASH: "The runs crash or run out of time",
           recovery.SCRIPT: "The runs do not pass the bot's own checks"}
STATUS, QUEUE = {"text": "📊 Status", "callback_data": "cstat:"}, {"text": "📋 Queue", "callback_data": "qrefresh:"}
REVIEWS = {"text": "🎬 Reviews", "callback_data": "creviews:"}


def open_slot(db: Any, now: datetime) -> datetime | None:
    """The first Reel slot within AHEAD that no Reel is booked for, nor named by an approval in its Undo time."""
    from . import cadence, post_schedule
    from .publishable import promised
    taken = cadence.taken(db, db.list_scheduled_posts(("pending", "posting")) + promised(db))
    day = now.astimezone(post_schedule.tz()).date()
    for n in range(3):
        slot = post_schedule.free_slot(day + timedelta(days=n), now, taken)
        if slot and slot - now <= AHEAD:
            return slot
    return None


def waiting(db: Any, now: datetime) -> list[str]:
    """The reviews that are yours to decide (review_state) of videos begun longer than WAITING ago; one
    that went on later counts from then."""
    from .review_state import yours
    from .worker_deadline import STARTED_PREFIX
    return [run for run in yours(db) if (at := recovery._at(
        db.get_setting(STARTED_PREFIX + run) or (db.get_run(run) or {}).get("created_at"))) and now - at >= WAITING]


def decided_at(db: Any) -> datetime | None:
    """When you last decided on a review, whatever you said."""
    with db._conn() as conn:
        return recovery._at(conn.execute("SELECT MAX(decision_timestamp) FROM approvals WHERE decision <> 'pending'"
                                         ).fetchone()[0])


def _paused_matter(db: Any, now: datetime) -> str:
    """One matter for PAUSE_AGAIN days of the same pause: "paused <when it began> <the day it last rang>"."""
    from .control import MAKING_PAUSED_KEY, PAUSED_KEY, is_paused
    pause = PAUSED_KEY if is_paused(db) else MAKING_PAUSED_KEY
    today = autopilot._midnight(now).date()
    with db._conn() as conn:
        row = conn.execute("SELECT updated_at FROM settings WHERE key = ?", (pause,)).fetchone()
        began = str(row[0]) if row else now.isoformat()
    kept = str(db.get_setting(KEY) or "").split(" ")
    if len(kept) == 3 and kept[:2] == ["paused", began] and (
            today - date.fromisoformat(kept[2])).days < PAUSE_AGAIN:
        return " ".join(kept)
    return f"paused {began} {today.isoformat()}"


def check(db: Any, now: datetime) -> dict[str, Any] | None:
    """{"slot", "why", "actions", "matter", "waits"} while it stands still, else None. `waits`: for you."""
    if not autopilot.active(db) or (slot := open_slot(db, now)) is None:
        return None
    from .control import MAKING_HELD, is_paused, making_paused, resume_button
    last, said = autopilot.finished_at(db), decided_at(db)
    old = waiting(db, now) if said is None or now - said >= UNDECIDED else []
    none_made = last is None or now - last >= NO_VIDEO
    if not old and not none_made:
        return None
    if making_paused(db):
        reason = "Everything is paused" if is_paused(db) else MAKING_HELD
        return {"slot": slot, "why": reason, "matter": _paused_matter(db, now), "waits": True,
                "actions": [resume_button(db)]}
    day = autopilot._midnight(now).date().isoformat()
    fault = _fault(db, now, last) if none_made else None
    if old:
        n = len(old)
        why = f"{n} finished video{' waits' if n == 1 else 's wait'} for your decision" + (
            f". {fault[0]}" if fault else "")   # and nothing new comes: both are said
        return {"slot": slot, "why": why, "matter": day, "actions": [REVIEWS], "waits": True}
    from .review_state import yours
    if fault is None and yours(db):
        return None   # the bot rests beside videos you are deciding on
    why, actions = fault or _next(db, now)
    return {"slot": slot, "why": why, "matter": day, "actions": actions, "waits": False}


def _fault(db: Any, now: datetime, last: datetime | None) -> tuple[str, list[dict[str, str]]] | None:
    """What stopped the latest run of the last day since the last finished video, None when none was stopped."""
    from .local_time import show
    since = (last or now - timedelta(days=30)).astimezone(UTC).isoformat()
    with db._conn() as conn:
        rows = [r[0] for r in conn.execute(
            "SELECT run_id FROM runs WHERE COALESCE(content_format, '') <> 'deep_dive' AND updated_at >= ? AND "
            "status IN ('failed', 'timed_out') ORDER BY updated_at DESC, rowid DESC", (since,))]
    failed = [run for i in rows if (run := db.get_run(i))]
    latest = recovery._at(failed[0].get("updated_at")) if failed else None
    died = [at for x in autopilot.died(db) if (at := recovery._at(x)) and now - at <= timedelta(days=1)]
    if died and (latest is None or died[-1] > latest):
        return REASONS[recovery.CRASH], [STATUS]
    if latest and now - latest <= timedelta(days=1):
        cause = recovery.cause_of(db, failed[0])
        first = recovery._at(failed[-1].get("updated_at")) or latest
        many = f"{len(failed)} runs have" if len(failed) > 1 else "one run has"
        why = f"{REASONS[cause]}: {many} stopped since {show(first.timestamp(), '%a %d %b')}"
        again = [{"text": "▶️ Start again", "callback_data": "v2.selfgo:"}] if autopilot.stopped(db, now) else []
        return why, [*again, QUEUE if cause in (recovery.PICTURES, recovery.FACTS) else STATUS]
    return None


def _next(db: Any, now: datetime) -> tuple[str, list[dict[str, str]]]:
    """What keeps the next run from starting."""
    if not autopilot.ready(db, now):
        return "No topic is ready to be made", [QUEUE, {"text": "💡 Ideas", "callback_data": "cideas:"}]
    _, why = autopilot.next_start(db, now, lambda: False)
    return (why[:1].upper() + why[1:]) if why else "No run has been made", [STATUS, QUEUE]


def tend(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> bool:
    """Rings when it stands still and has not rung today, within your hours; takes the message away when it does not."""
    from . import notifications
    from .local_time import local, show
    now = now or datetime.now(UTC)
    found = check(db, now)
    if not found:
        notifications.resolve(db, KEY)
        return False
    if not FROM <= local(now).hour < UNTIL or db.get_setting(KEY) == found["matter"]:
        return False
    today = autopilot._midnight(now).timestamp()
    if not found["waits"] and any((item := notifications.open_item(db, key)) and float(item["pushed_at"] or 0) >= today
                                  for key in SAID):
        return False   # that ring of today has said why no video is made
    slot = show(found["slot"].timestamp(), "%a %d %b %H:%M %Z")
    notifications.say(notify, f"⚠️ <b>No Reel for {html.escape(slot)}</b>\n\n{html.escape(found['why'], quote=False)}.",
                      group="needs", section="needs", key=KEY, replace=True, matter=found["matter"],
                      actions=found["actions"])
    db.set_setting(KEY, found["matter"])
    return True
