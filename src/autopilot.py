"""Work by itself (rc98): what the daemon starts without a tap, within which limits, and what stops it.

After a run that failed the next one starts at once (recovery says what becomes of its topic), at most
AUTOPILOT_STARTS_PER_DAY runs a day with the daily one. Everything is asked of the records each time (`next_start`), so
a restart in the middle changes nothing. Nothing starts while the switch is off, everything is paused, a cap or the
day's money is used up, a paid key has no cap, or `stopped` says that the fault is not the topic's: STOP_CRASHES
crashes or STOP_FAILURES failures of our own checks in a row, with no finished video between them.
The daily run goes on, one probe a day; a finished video, a new version or your tap ends the stop.

A finished video needs your approval as before: nothing here, and nothing it calls, decides a review, books or posts
(tests/test_rc98_autopilot_guard.py)."""
from __future__ import annotations

import html
import json
import logging
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config, recovery

log = logging.getLogger(__name__)

SWITCH = "autopilot"          # "off": not by itself; anything else: on
LIVE = "autopilot-live"       # "1" while a daemon that posts for real runs on this database
WHY_NOT = "autopilot-why-not"   # {"day", "why"}: why no run started by itself at the last look (rc103)
PREVIEW = "preview-day"
LOG = "autopilot-day"         # {"day", "starts": [{"at", "what", "run"}], "until", "why", "full"}
CLEARED = "autopilot-cleared"   # when you let the runs start again after a stop
STOP_KEY = "autopilot-stopped"
DIED = "autopilot-died"         # [when a worker died before it had a run on record], the last few
STOP_CRASHES, STOP_FAILURES = 2, 5
DISK_GB = 10.0
REJECTED_ENOUGH = 2   # in one day: what is made does not please you, so only the daily run goes on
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


def handles(db: Any, run_id: str) -> bool:
    """Whether the bot itself goes on after this failed run, so that it need not ring: its topic is tried again. Noted
    here when nothing has yet (a crash is said by the daemon before its next look)."""
    if not active(db):
        return False
    row = recovery.note(db, run_id)
    return bool(row and recovery.words(db, str((db.get_run(run_id) or {}).get("topic_id") or ""), row))


# ------------------------------------------------------------------ the day
def _midnight(now: datetime) -> datetime:
    return recovery.tomorrow(now) - timedelta(days=1)


def day(db: Any, now: datetime) -> dict[str, Any]:
    kept, today = recovery._load(db, LOG), _midnight(now).date().isoformat()
    return kept if kept.get("day") == today else {"day": today, "starts": []}


def _record(db: Any, now: datetime, *, key: str = LOG, entry: dict[str, Any] | None = None,
            ending: str = "", connection: Any = None, **fields: Any) -> None:
    """The launcher, an earlier worker's completion and a new claim must not overwrite each other."""
    date = _midnight(now).date().isoformat()
    with (nullcontext(connection) if connection is not None else db._conn()) as conn:
        if connection is None:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        saved = json.loads(row[0]) if row and row[0] else {}
        if saved.get("day", "") > date:
            return  # a late completion from yesterday
        if saved.get("day") != date:
            saved = {"day": date, "starts": []}
        if entry is not None:
            saved = {"day": date, "starts": [*saved["starts"], entry]}
        elif ending and (not saved["starts"] or saved["starts"][-1].get("attempt") != ending):
            return  # the new attempt owns the day's outcome
        saved.update(fields)
        conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                     (key, json.dumps(saved), datetime.now(UTC).isoformat()))


def started(db: Any, now: datetime, what: str = "run", run: str = "", *,
            preview: bool = False, attempt: str = "", connection: Any = None) -> str:
    """Count launches before starting. Keep the development schedule separate from the automatic spending log."""
    attempt = attempt or uuid.uuid4().hex
    entry = {"at": now.isoformat(), "what": what, "run": run, "attempt": attempt}
    _record(db, now, key=PREVIEW if preview else LOG, entry=entry, connection=connection)
    return attempt


def claimed(db: Any, run: str, attempt: str) -> None:
    """Bind the actual Reel even after a crash. A documentary child never displaces its Reel or unlocks spend."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        kind = conn.execute("SELECT content_format FROM runs WHERE run_id=?", (run,)).fetchone()
        if not kind or kind[0] == config.LONG_RUN:
            return
        for key in (LOG, PREVIEW):
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if not row or not row[0]:
                continue
            record = json.loads(row[0])
            changed = False
            for entry in record.get("starts", []):
                if attempt and entry.get("attempt") == attempt:
                    entry["run"] = run
                elif entry.get("run") == run:
                    entry["run"] = ""  # the same run resumed independently
                else:
                    continue
                changed = True
            if changed:
                conn.execute("UPDATE settings SET value=?, updated_at=? WHERE key=?",
                             (json.dumps(record), datetime.now(UTC).isoformat(), key))


def attempts_since(db: Any, since: float, *, previews: bool = False) -> list[dict[str, Any]]:
    """Existing creation dates stay intact. The date of a resumed Reel's new attempt belongs to this launch."""
    if not hasattr(db, "get_setting"):
        return []
    runs = []
    for key in ((LOG, PREVIEW) if previews else (LOG,)):
        log = recovery._load(db, key)
        # A frozen clock or two fast launches can have the same timestamp. Last receipt wins a tie.
        for entry in reversed(log.get("starts", [])):
            if not isinstance(entry, dict) or not entry.get("run"):
                continue
            try:
                launch = datetime.fromisoformat(entry["at"])
                if launch.tzinfo is None or _midnight(launch).date().isoformat() != log.get("day"):
                    continue
                at = launch.timestamp()
            except (TypeError, KeyError, ValueError, OverflowError, OSError):
                continue
            if at < since:
                continue
            run = db.get_run(entry["run"])
            if run and run.get("content_format") != config.LONG_RUN:
                runs.append({**run, "attempt_at": at})
    return sorted(runs, key=lambda r: r["attempt_at"], reverse=True)


def latest_run(db: Any, now: datetime, *, previews: bool = False) -> dict[str, Any]:
    """The latest automatic Reel from the same day. A following day's start is never yesterday's outcome."""
    first = _midnight(now)
    return next((r for r in attempts_since(db, first.timestamp(), previews=previews)
                 if _midnight(datetime.fromtimestamp(r["attempt_at"], UTC)) == first), {})


AS_USUAL = ("it is switched off", "everything is paused", "making is paused", "the daily run comes first",
            "today has its video",
            "enough finished videos are ahead", "a run is on record as being made",
            "runs kept failing for one reason")   # no news: the plan itself, or said by a line of its own


def looked(db: Any, now: datetime, why: str) -> None:
    """Keeps why nothing starts by itself (next_start's answer, "" when something does): it stood only in the log."""
    kept = {"day": _midnight(now).date().isoformat(), "why": "" if why in AS_USUAL else why}
    if recovery._load(db, WHY_NOT) != kept:
        db.set_setting(WHY_NOT, json.dumps(kept))


def holds_back(db: Any, now: datetime) -> str:
    """Why the bot starts no other run now, by its last look today; "" when nothing out of the usual does."""
    kept = recovery._load(db, WHY_NOT)
    if not active(db) or kept.get("day") != _midnight(now).date().isoformat():
        return ""
    return str(kept.get("why") or "")


def ended(db: Any, now: datetime, status: str | None, start: dict[str, Any] | None = None,
          until: datetime | None = None, *, attempt: str = "") -> None:
    """How that start ended when no run speaks for it: the next one waits for `until`, or for a topic to be ready."""
    if start and status == "refused":
        recovery.give_up(db, start["topic"])
    fields: dict[str, Any] = {}
    if status == "died":   # its worker ended before it had a run on record: no run tells of it
        db.set_setting(DIED, json.dumps([*died(db), now.isoformat()][-5:]))
        fields = {"until": (now + AGAIN_IN).isoformat(), "why": "a run died before it began"}
    elif status == "waiting_research":
        fields = {"until": (until or now + AGAIN_IN).isoformat(), "why": "Wikipedia asked us to wait"}
    elif status in ("preflight_failed", "refused"):
        fields = {"until": (now + AGAIN_IN).isoformat(), "why": "a check before the start failed"}
    if fields:
        _record(db, now, ending=attempt, **fields)


def made(db: Any, now: datetime) -> bool:
    """Whether the day has its video: a run of today that reached your review, or an earlier one that went on today."""
    from . import today
    start = _midnight(now).timestamp()
    return any(r["status"] in FINISHED for r in today.runs_since(db, start))


# ------------------------------------------------------------------ money
def day_spend(db: Any, now: datetime) -> float:
    """Everything since midnight, runs included: AI, pictures, motion, voice and music."""
    since = _midnight(now).astimezone(UTC).isoformat()
    with db._conn() as conn:
        return float(sum(conn.execute(f"SELECT COALESCE(SUM(cost_usd), 0) FROM {table} WHERE created_at >= ?",
                                      (since,)).fetchone()[0] for table in ("llm_usage", "media_usage")))


def uncapped(db: Any = None) -> str:
    """Why nothing starts by itself while a paid key has no cap: for Claude 0 means "no cap", for every other one
    0 means "never called" (config)."""
    from . import claude_first
    if (config.is_configured(config.ANTHROPIC_API_KEY) and config.CLAUDE_MONTHLY_BUDGET_USD <= 0
            and not claude_first.on(db)):   # it has a cap of its own
        return "Claude has no monthly limit"
    return ""


def money(db: Any, now: datetime, quota: Callable[[], Any], room: float = EPISODE_USD) -> str:
    """Why no money may be spent by itself now, "" when it may. `quota`: as cadence.plan_second's. Until the day has
    its video its limit is lower: a day that ends without one stays cheap."""
    from . import cadence
    if why := uncapped(db):
        return why
    from . import claude_first
    spent = day_spend(db, now)
    if claude_first.on(db):   # its own cap, after which Gemini goes on: no reason to stop a day
        spent -= claude_first.spent(db, _midnight(now))
    limit = config.AUTOPILOT_DAY_USD if made(db, now) else min(config.AUTOPILOT_NO_VIDEO_USD, config.AUTOPILOT_DAY_USD)
    if spent + room > limit:
        return f"today's limit of ${limit:g} is nearly used (${spent:.2f})"
    dear = cadence._too_dear(db, quota, now, 1.0)
    if dear is None:
        return "the voice plan cannot be read"
    return "" if dear == cadence.NOT_KNOWN else dear


# ------------------------------------------------------------------ a fault that is not the topic's
def finished_at(db: Any) -> datetime | None:
    """When a video last reached your review for the first time: never when it was posted, booked or sent again since
    (review: an older Reel that went out ended the stop). One sent again counts from its run's start."""
    with db._conn() as conn:
        row = conn.execute(
            "SELECT MAX(CASE WHEN COALESCE(a.revision, 0) = 0 THEN a.created_at ELSE r.created_at END) "
            "FROM approvals a JOIN runs r ON r.run_id = a.run_id WHERE COALESCE(r.content_format, '') <> 'deep_dive'"
        ).fetchone()
    return recovery._at(row[0])


def stopped(db: Any, now: datetime | None = None) -> dict[str, str] | None:
    """{"why", "matter", "run"} while the runs keep failing for reasons that are ours, else None: it ends the extra
    starts, never the daily run, which goes on as one probe a day. Counted since the last finished video, this version
    and your tap: scripts, checks and crashes. A provider that was out, too few facts and missing pictures are no
    fault of the pipeline."""
    since = max(filter(None, (recovery.release_at(db), recovery._at(db.get_setting(CLEARED)), finished_at(db))),
                default=None)
    with db._conn() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT run_id FROM runs WHERE COALESCE(content_format, '') <> 'deep_dive' AND updated_at >= ? AND "
            "status IN ('failed', 'timed_out') ORDER BY updated_at DESC, rowid DESC LIMIT 30",
            (since.astimezone(UTC).isoformat() if since else "",))]
    failures = [(str(run.get("updated_at")), recovery.cause_of(db, run), run) for i in ids
                if (run := db.get_run(i)) and not recovery.yours_to_send(db, run)]   # its video passed the checks
    failures += [(at, recovery.CRASH, {}) for at in died(db) if since is None or (
        when := recovery._at(at)) and when >= since]
    ours = sorted((f for f in failures if f[1] in (recovery.SCRIPT, recovery.CRASH)), key=lambda f: f[0], reverse=True)
    if not ours:
        return None
    run = next((str(f[2]["run_id"]) for f in ours if f[2]), "")
    crashes = [f[1] for f in ours[:STOP_CRASHES]]
    if crashes == [recovery.CRASH] * STOP_CRASHES:
        return {"why": f"The last {STOP_CRASHES} runs crashed or ran out of time.", "matter": "crash", "run": run}
    if len(ours) >= STOP_FAILURES:
        return {"why": f"The last {STOP_FAILURES} runs did not pass the bot's own checks.", "matter": "row",
                "run": run}
    return None


def died(db: Any) -> list[str]:
    """When a worker last died before its run was on record: nothing else tells of it."""
    try:
        kept = json.loads(db.get_setting(DIED) or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in kept] if isinstance(kept, list) else []


def go_on(db: Any, now: datetime | None = None) -> None:
    """Your tap: the runs start again, and only failures from now on count."""
    from . import notifications
    db.set_setting(CLEARED, (now or datetime.now(UTC)).isoformat())
    notifications.resolve(db, STOP_KEY)


def say_stopped(db: Any, notify: Callable[..., Any], stop: dict[str, str] | None) -> None:
    """One ring for each stop; it goes when it ends."""
    from . import notifications
    if not stop:
        notifications.resolve(db, STOP_KEY)
        return
    if notifications.has_open(db, STOP_KEY):
        return
    notifications.say(
        notify, "⛔ <b>No extra run starts</b>\n\n" + html.escape(stop["why"]) + "\n\nThe topics are probably not the "
        "problem. The daily run goes on; a finished video or the next version ends this, or you do. "
        "Booked Reels go out as planned.",
        group="needs", section="needs", key=STOP_KEY, matter=stop["matter"], run=stop["run"] or None,
        actions=[{"text": "▶️ Start again", "callback_data": "v2.selfgo:"}] + (
            [{"text": "Details", "callback_data": f"chist:{db.run_key(stop['run'])}"}] if stop["run"] else []))


# ------------------------------------------------------------------ what starts next
def tend(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> None:
    """The records brought up to date: failures noted, what is due put back, a stop said. Costs nothing."""
    from .control import making_paused
    now = now or datetime.now(UTC)
    recovery.sweep(db, now)
    if not making_paused(db):
        recovery.due_again(db, now)
    say_stopped(db, notify, stopped(db, now))


def next_start(db: Any, now: datetime, quota: Callable[[], Any]) -> tuple[dict[str, Any] | None, str]:
    """(the run that starts now, "") or (None, why not). {"what": "again"}: the next topic, for a day without a video;
    "resume" or "version": one that names its run (recovery.direct). Asked while nothing runs or waits to run."""
    from . import today
    from .control import is_paused, making_paused
    if not active(db):
        return None, "it is switched off"
    if making_paused(db):
        return None, "everything is paused" if is_paused(db) else "making is paused"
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
    runs = today.runs_since(db, _midnight(now).timestamp())
    if db.get_active_progress() or any(r["status"] in today.MAKING for r in runs):   # by an older process, it may be
        return None, "a run is on record as being made"
    if latest_run(db, now).get("status") == "cancelled":
        return None, "you cancelled today's run"
    if rejected(db, now) >= REJECTED_ENOUGH:
        return None, f"you rejected {REJECTED_ENOUGH} videos today"
    chosen = recovery.direct(db, now)
    if chosen is None:
        from . import stock
        if stock.full(db):
            return None, "enough finished videos are ahead"
        if made(db, now) and not stock.wanted(db):
            return None, "today has its video"
        if why := stock.none_passes(db):
            return None, why
        if made(db, now) and _disk_short():
            return None, "the disk is nearly full"
        if waits := provider_waits(db, now):
            return None, f"a service was out; asked again {waits}"
        if not ready(db, now):
            return None, "no topic is ready"
    elif _disk_short():   # a run that goes on is made beside what there is, whatever the day has
        return None, "the disk is nearly full"
    if why := money(db, now, quota):
        return None, why
    if chosen is None:
        return {"what": "again"}, ""
    return {"what": "resume" if "resume" in chosen else "version", **chosen}, ""


def after_cancel(db: Any, run_id: str, now: datetime | None = None) -> str:
    """What still starts by itself today once this run is cancelled, as one sentence; "" when nothing is known of it.
    Only the extra runs end with a cancelled one (next_start): the daily run asks for the pause and the stock alone."""
    from . import stock, today
    from .control import MAKING_HELD, is_paused, making_paused
    from .local_time import show
    now = now or datetime.now(UTC)
    if not active(db):
        return ""
    if is_paused(db):
        return "Everything is paused, so no other video is started by itself until you resume."
    if making_paused(db):
        return MAKING_HELD
    due = today.due_time(db, now.timestamp())
    if due is None:
        return ""
    if today.waiting(db):
        return "Today's daily run waits for this one and starts after it."
    if now < due:
        rests_ = " unless enough finished videos are still ahead then" if stock.full(db) else ""
        return f"Today's daily run still starts at {show(due.timestamp(), '%H:%M %Z')}{rests_}."
    if latest_run(db, now).get("run_id") != run_id:
        return ""
    return "Today's daily run has had its turn, and no other video is started by itself today."


def rejected(db: Any, now: datetime) -> int:
    """How many videos you have rejected today."""
    with db._conn() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM approvals WHERE decision = 'rejected' AND "
                                "decision_timestamp >= ?", (_midnight(now).astimezone(UTC).isoformat(),)).fetchone()[0])


def _disk_short() -> bool:
    """Under DISK_GB free no video is made ahead; a day's own needs what the pre-flight asks (5 GB)."""
    import shutil
    try:
        return shutil.disk_usage(str(config.BASE_DIR)).free < DISK_GB * 1024 ** 3
    except OSError:
        return True


def rests(db: Any, now: datetime) -> bool:
    """The daily run is not wanted: enough is ahead. Kept for the day, so that no page calls it a lost one."""
    from . import stock
    if not active(db) or not stock.full(db):
        return False
    _record(db, now, full=stock.count(db))
    return True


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
    now = now or datetime.now(UTC)
    n, why = len(day(db, now)["starts"]), holds_back(db, now)
    return f"🤖 Works by itself: {n} of {config.AUTOPILOT_STARTS_PER_DAY} runs today" + (
        f"\n   None starts now: {html.escape(why)}" if why else "")


LEAVE = "v2.selfleave"   # + topic token: you leave a failed topic
LEAVE_SHOWN = 6


def leave_button(topic_id: str, name: str = "") -> dict[str, str]:
    from .telegram_images import topic_callback
    return {"text": f"✋ Leave {name or 'this one'}", "callback_data": topic_callback(LEAVE, topic_id)}


def leave(db: Any, ref: str) -> str:
    """Your tap on it, in one line for the page."""
    from .db import short_title
    from .telegram_images import topic_ref
    topic = next((t for t in db.list_all_topics() if topic_ref(t["id"]) == ref.strip()), None)
    if topic is None or not recovery.leave(db, topic["id"]):
        return "Nothing to leave: the bot does not try that topic again."
    return f"✋ {html.escape(short_title(topic['title']))} is left alone. Queue has it under Set aside."


def _tried_again(db: Any) -> list[tuple[str, str]]:
    """(topic, its short name) of those the bot tries again by itself."""
    from .db import short_title
    return [(tid, short_title((db.get_topic_by_id(tid) or {}).get("title") or tid))
            for tid, row in recovery.records(db).items() if recovery.words(db, tid, row)]


def screen(db: Any, now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    from . import claude_first
    now, on = now or datetime.now(UTC), switched_on(db)
    lines = ["🤖 <b>Work by itself</b>", "", f"Now: <b>{'on' if on else 'off'}</b>", "",
             f"After a run that failed the next topic starts at once, at most {config.AUTOPILOT_STARTS_PER_DAY} runs a "
             "day. A topic that failed is tried again by itself: the next day, with more pictures, or after the next "
             "version.",
             "", f"Limit: ${config.AUTOPILOT_DAY_USD:g} a day for everything, "
             f"${config.AUTOPILOT_NO_VIDEO_USD:g} while the day has no video; today ${day_spend(db, now):.2f}."
             + (" Claude is not counted in it: it has its own cap." if claude_first.on(db) else ""),
             "You approve every video, as before. ⏸ Pause stops this too."]
    if on and active(db):
        from . import day_worker
        lines += ["", day_worker.line(db, now)]
    if on and (why := uncapped(db)):
        lines += ["", f"⚠️ Only the daily run starts: {html.escape(why)}."]
    stop = stopped(db, now) if on and active(db) else None
    if on and not stop and (why := holds_back(db, now)):
        lines += ["", f"🕒 No run starts now: {html.escape(why)}."]
    if stop:
        lines += ["", f"⛔ Only the daily run starts: {html.escape(stop['why'])}"]
    if on and active(db):
        from . import stock
        most = stock.target(db)
        lines += ["", stock.line(db) or "📦 No videos are made ahead: one a day."]
    rows = [[{"text": "Turn it off" if on else "Turn it on", "callback_data": f"v2.selfset:{'off' if on else 'on'}"}]]
    if on and active(db):
        rows.append([{"text": ("✅ " if n == most else "") + (f"{n} ahead" if n else "One a day"),
                      "callback_data": f"v2.selfstock:{n}"} for n in stock.TARGETS])
    from . import commons_pause
    if commons_pause.paused(db):
        lines += ["", "Picture searches paused. Saved photos and scheduled posts are unaffected."]
        rows.append([{"text": "Resume picture searches", "callback_data": "v2.selfpics:resume"}])
    else:
        rows.append([{"text": "Pause picture searches", "callback_data": "v2.selfpics:pause"}])
    if stop:
        rows.insert(0, [{"text": "▶️ Start again", "callback_data": "v2.selfgo:"}])
    if on and active(db) and (again := _tried_again(db)):
        lines += ["", "<b>Tried again by itself</b>"] + [
            f"• {html.escape(name)}: {recovery.words(db, tid)}" for tid, name in again[:LEAVE_SHOWN]]
        if len(again) > LEAVE_SHOWN:
            lines.append(f"<i>and {len(again) - LEAVE_SHOWN} more</i>")
        from .db import name_within
        rows += [[leave_button(tid, name_within(name, 18))] for tid, name in again[:LEAVE_SHOWN]]
    return "\n".join(lines), rows
