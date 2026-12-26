"""Work by itself (rc98): what the daemon starts without a tap, within which limits, and what stops it.

After a run that failed the next one starts at once (recovery says what becomes of its topic), at most
AUTOPILOT_STARTS_PER_DAY runs a day with the daily one. Everything is asked of the records each time (`next_start`), so
a restart in the middle changes nothing. Nothing starts while the switch is off, everything is paused, a cap or the
day's money is used up, a paid key has no cap, or `stopped` says that the fault is not the topic's: the same failure on
STOP_TOPICS topics or STOP_CRASHES crashes, with no finished video between them. A new version or your tap ends that.

A finished video needs your approval as before: nothing here, and nothing it calls, decides a review, books or posts
(tests/test_rc98_autopilot_guard.py)."""
from __future__ import annotations

import html
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config, recovery

log = logging.getLogger(__name__)

SWITCH = "autopilot"          # "off": not by itself; anything else: on
LIVE = "autopilot-live"       # "1" while a daemon that posts for real runs on this database
LOG = "autopilot-day"         # {"day", "starts": [{"at", "what", "run"}], "until", "why", "empty"}
CLEARED = "autopilot-cleared"   # when you let the runs start again after a stop
STOP_KEY = "autopilot-stopped"
STOP_TOPICS, STOP_CRASHES = 3, 2
EPISODE_USD = 2.0             # a start leaves room for one episode under the day's limit
AFTER_DUE = timedelta(minutes=10)   # the daily run has the first turn
AGAIN_IN = timedelta(hours=1)       # a check that refused the start is asked again
FINISHED = ("pending_approval", "approved", "scheduled", "publishing", "published", "publish_unknown", "rejected",
            "regenerate", "simulated", "timeout")


def switched_on(db: Any) -> bool:
    return db.get_setting(SWITCH) != "off"


def switch(db: Any, on: bool) -> None:
    db.set_setting(SWITCH, "on" if on else "off")


def active(db: Any) -> bool:
    """Whether the bot works by itself here: the switch is on and the daemon posts for real (never the test bot)."""
    try:
        return switched_on(db) and db.get_setting(LIVE) == "1"
    except Exception as e:  # noqa: BLE001 - a record that cannot be read promises nothing
        log.debug("Work by itself could not be read: %s", e)
        return False


def words(db: Any, topic_id: str) -> str:
    """What the bot does about a topic that failed, "" when it does not work by itself here or leaves it to you."""
    try:
        return recovery.words(db, topic_id) if active(db) else ""
    except Exception as e:  # noqa: BLE001 - asked while a failure is being said: never in its way
        log.debug("What becomes of %s could not be read: %s", topic_id, e)
        return ""


# ------------------------------------------------------------------ the day
def _midnight(now: datetime) -> datetime:
    return recovery.tomorrow(now) - timedelta(days=1)


def day(db: Any, now: datetime) -> dict[str, Any]:
    kept, today = recovery._load(db, LOG), _midnight(now).date().isoformat()
    return kept if kept.get("day") == today else {"day": today, "starts": []}


def started(db: Any, now: datetime, what: str = "run", run: str = "") -> None:
    """A run by itself starts now (the daily one too). `run`: the earlier run it goes on with."""
    today = day(db, now)
    today = {"day": today["day"], "starts": [*today["starts"], {"at": now.isoformat(), "what": what, "run": run}]}
    db.set_setting(LOG, json.dumps(today))


def ended(db: Any, now: datetime, status: str | None, start: dict[str, Any] | None = None, until: datetime | None = None
          ) -> None:
    """How that start ended when no run speaks for it: the next one waits for `until`, or for a topic to be ready."""
    if start and status == "refused":
        recovery.give_up(db, start["topic"])
    fields: dict[str, Any] = {}
    if status == "queue_empty":
        fields = {"empty": True, "why": "no topic is ready"}
    elif status == "waiting_research":
        fields = {"until": (until or now + AGAIN_IN).isoformat(), "why": "Wikipedia asked us to wait"}
    elif status in ("preflight_failed", "refused"):
        fields = {"until": (now + AGAIN_IN).isoformat(), "why": "a check before the start failed"}
    if fields:
        db.set_setting(LOG, json.dumps({**day(db, now), **fields}))


def made(db: Any, now: datetime) -> bool:
    """Whether the day has its video: a run of today that reached your review, or an earlier one that went on today."""
    from . import today
    start = _midnight(now).timestamp()
    if any(r["status"] in FINISHED for r in today.runs_since(db, start)):
        return True
    return any((db.get_run(s["run"]) or {}).get("status") in FINISHED for s in day(db, now)["starts"] if s.get("run"))


# ------------------------------------------------------------------ money
def day_spend(db: Any, now: datetime) -> float:
    """Everything since midnight, runs included: AI, pictures, motion, voice and music."""
    since = _midnight(now).astimezone(UTC).isoformat()
    with db._conn() as conn:
        return float(sum(conn.execute(f"SELECT COALESCE(SUM(cost_usd), 0) FROM {table} WHERE created_at >= ?",
                                      (since,)).fetchone()[0] for table in ("llm_usage", "media_usage")))


def uncapped() -> str:
    """Why nothing starts by itself while a paid key has no cap: for Claude 0 means "no cap" (config)."""
    if config.is_configured(config.ANTHROPIC_API_KEY) and config.CLAUDE_MONTHLY_BUDGET_USD <= 0:
        return "Claude has no monthly limit (CLAUDE_MONTHLY_BUDGET_USD is 0)"
    return ""


def money(db: Any, now: datetime, quota: Callable[[], Any], room: float = EPISODE_USD) -> str:
    """Why no money may be spent by itself now, "" when it may. `quota`: as cadence.plan_second's."""
    from . import cadence
    if why := uncapped():
        return why
    spent = day_spend(db, now)
    if spent + room > config.AUTOPILOT_DAY_USD:
        return f"today's limit of ${config.AUTOPILOT_DAY_USD:g} is nearly used (${spent:.2f})"
    dear = cadence._too_dear(db, quota, now, 1.0)
    if dear is None:
        return "the voice plan cannot be read"
    return "" if dear == cadence.NOT_KNOWN else dear


# ------------------------------------------------------------------ a fault that is not the topic's
def stopped(db: Any, now: datetime | None = None) -> dict[str, str] | None:
    """{"why", "run"} while runs keep failing for one reason, else None. Failures of a provider never count."""
    since = max(filter(None, (recovery.release_at(db), recovery._at(db.get_setting(CLEARED)))), default=None)
    with db._conn() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT run_id FROM runs WHERE COALESCE(content_format, '') <> 'deep-dive' AND updated_at >= ? AND status "
            f"IN ('failed', 'timed_out', {', '.join('?' * len(FINISHED))}) "
            "ORDER BY updated_at DESC, rowid DESC LIMIT 20",
            (since.astimezone(UTC).isoformat() if since else "", *FINISHED))]
    topics: dict[str, set[str]] = {}
    crashes, only_crashes = 0, True
    for run_id in ids:
        run = db.get_run(run_id) or {}
        if run.get("status") in FINISHED:
            break
        cause = recovery.cause_of(db, run)
        if cause == recovery.PROVIDER:
            continue
        only_crashes = only_crashes and cause == recovery.CRASH
        crashes += only_crashes
        if crashes >= STOP_CRASHES:
            return {"why": f"The last {STOP_CRASHES} runs crashed or ran out of time.", "run": ids[0]}
        seen = topics.setdefault(recovery.signature(db, run), set())
        seen.add(str(run.get("topic_id")))
        if len(seen) >= STOP_TOPICS:
            from .notifications import clip
            return {"why": f"The same failure on {STOP_TOPICS} topics: {clip(str(run.get('error')), 160)}",
                    "run": ids[0]}
    return None


def go_on(db: Any, now: datetime | None = None) -> None:
    """Your tap: the runs start again, and only failures from now on count."""
    from . import notifications
    db.set_setting(CLEARED, (now or datetime.now(UTC)).isoformat())
    notifications.resolve(db, STOP_KEY)


def say_stopped(db: Any, notify: Callable[..., Any], stop: dict[str, str] | None) -> None:
    """One ring for each stop; it goes when the runs start again."""
    from . import notifications
    if not stop:
        notifications.resolve(db, STOP_KEY)
        return
    if notifications.has_open(db, STOP_KEY):
        return
    notifications.say(
        notify, "⛔ <b>No run starts by itself</b>\n\n" + html.escape(stop["why"]) + "\n\nThe topics are probably not "
        "the problem. The next version starts the runs again, or you do. Booked Reels go out as planned.",
        group="needs", section="needs", key=STOP_KEY, matter=stop["run"], run=stop["run"],
        actions=[{"text": "▶️ Start again", "callback_data": "v2.selfgo:"},
                 {"text": "Details", "callback_data": f"chist:{db.run_key(stop['run'])}"}])


# ------------------------------------------------------------------ what starts next
def tend(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> None:
    """The records brought up to date: failures noted, what is due put back, a stop said. Costs nothing."""
    from .control import is_paused
    now = now or datetime.now(UTC)
    recovery.sweep(db, now)
    if not is_paused(db):
        recovery.due_again(db, now)
    say_stopped(db, notify, stopped(db, now))


def next_start(db: Any, now: datetime, quota: Callable[[], Any]) -> tuple[dict[str, Any] | None, str]:
    """(the run that starts now, "") or (None, why not). {"what": "again"}: the next topic, for a day without a video;
    "resume" or "version": one that names its run (recovery.direct). Asked while nothing runs or waits to run."""
    from . import today
    from .control import is_paused
    if not active(db):
        return None, "it is switched off"
    if is_paused(db):
        return None, "everything is paused"
    if stopped(db, now):
        return None, "runs kept failing for one reason"
    log_ = day(db, now)
    if len(log_["starts"]) >= config.AUTOPILOT_STARTS_PER_DAY:
        return None, f"{config.AUTOPILOT_STARTS_PER_DAY} runs a day are the limit"
    due = today.due_time(db, now.timestamp())
    if due is None or now < due + (timedelta(0) if log_["starts"] else AFTER_DUE):
        return None, "the daily run comes first"
    if now + timedelta(seconds=config.run_deadline_limits()[0]) > recovery.tomorrow(now):
        return None, "it is too late today"
    if (until := recovery._at(log_.get("until"))) and until > now:
        return None, log_.get("why") or "it waits"
    chosen = recovery.direct(db, now)
    if chosen is None:
        if made(db, now):
            return None, "today has its video"
        latest = next(iter(today.runs_since(db, _midnight(now).timestamp())), None)
        if latest and latest["status"] in today.MAKING:   # its process ended: the daemon's own look clears it first
            return None, "a run is on record as being made"
        if latest and latest["status"] == "cancelled":
            return None, "you cancelled today's run"
        if waits := provider_waits(db, now):
            return None, f"a service was out; asked again {waits}"
        if not ready(db, now):
            return None, "no topic is ready"
    if why := money(db, now, quota):
        return None, why
    if chosen is None:
        return {"what": "again"}, ""
    return {"what": "resume" if "resume" in chosen else "version", **chosen}, ""


def provider_waits(db: Any, now: datetime) -> str:
    """When the provider that stopped the last run is asked again, "" when it need not be waited for."""
    from .local_time import show
    due = [at for row in recovery.records(db).values() if row.get("cause") == recovery.PROVIDER
           and row.get("state") == recovery.AGAIN and (at := recovery._at(row.get("due"))) and at > now
           and (failed := recovery._at(row.get("at"))) and failed >= _midnight(now)]
    return show(min(due).timestamp(), "at %H:%M %Z") if due else ""


def ready(db: Any, now: datetime) -> bool:
    """Whether a topic can be made now that has not just failed."""
    from . import topic_intake
    from .db import QueueEmpty
    try:
        topics = topic_intake.for_today(db.ranked_topics())
    except QueueEmpty:
        return False
    rest = recovery.resting(db, now)
    return any(t["id"] not in rest and topic_intake.state(t).ready for t in topics)


def arguments(start: dict[str, Any]) -> dict[str, Any]:
    """main.production_run's words for a start."""
    if start["what"] == "resume":
        return {"extra": None, "resume": start["resume"]}
    if start["what"] == "version":
        return {"extra": ["--topic-id", start["topic"], "--regenerate-from", start["version"]], "resume": None}
    return {"extra": ["--scheduled"], "resume": None}


# ------------------------------------------------------------------ the page
def line(db: Any, now: datetime | None = None) -> str:
    """One line for Status."""
    if not switched_on(db):
        return "🤖 Work by itself: off"
    if not active(db):
        return ""
    n = len(day(db, now or datetime.now(UTC))["starts"])
    return f"🤖 Works by itself: {n} of {config.AUTOPILOT_STARTS_PER_DAY} runs today"


def screen(db: Any, now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    now, on = now or datetime.now(UTC), switched_on(db)
    lines = ["🤖 <b>Work by itself</b>", "", f"Now: <b>{'on' if on else 'off'}</b>", "",
             f"After a run that failed the next topic starts at once, at most {config.AUTOPILOT_STARTS_PER_DAY} runs a "
             "day. A topic that failed is tried again by itself: the next day, with more pictures, or after the next "
             "version.",
             "", f"Limit: ${config.AUTOPILOT_DAY_USD:g} a day for everything; today ${day_spend(db, now):.2f}.",
             "You approve every video, as before. ⏸ Pause stops this too."]
    if on and active(db):
        from . import day_worker
        lines += ["", day_worker.line(db, now)]
    if on and (why := uncapped()):
        lines += ["", f"⚠️ Only the daily run starts: {html.escape(why)}."]
    stop = stopped(db, now) if on and active(db) else None
    if stop:
        lines += ["", f"⛔ No run starts: {html.escape(stop['why'])}"]
    rows = [[{"text": "Turn it off" if on else "Turn it on", "callback_data": f"v2.selfset:{'off' if on else 'on'}"}]]
    if stop:
        rows.insert(0, [{"text": "▶️ Start again", "callback_data": "v2.selfgo:"}])
    return "\n".join(lines), rows
