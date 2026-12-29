"""What becomes of a topic whose run failed (rc98): one retry rule for each cause, so nobody has to put it back.

  provider   out, over its quota, or Wikimedia: again after 1 h, 6 h, then once a day; a run that kept its work goes on
  pictures   too few: back in the queue, where the gate holds it until it has more; enough, but not for its story: when
             the set has changed, or after a release. A run that has its voice goes on itself, with its script and voice
  facts      looked up again after a week, twice at most
  crash      once more the next day, then after a release
  script     a script or a gate that refused, or anything unknown: once more the next day; the same failure again, or a
             third one: once after each of the next two releases
  you        rejected or cancelled: never by itself

The code cannot know that a failure is a bug, only that it came back; the few tries carry that risk. `note` writes one
row in `settings` for a topic, `due_again` puts back what is due. Nothing here starts, approves or posts anything."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config

log = logging.getLogger(__name__)

SHORT_FOR_A_LINE = "short-for-a-line:"   # + topic id: a line no picture could be had for; more are looked for at night
LINE_AGAIN = timedelta(days=7)           # the next search of a set that left its run waiting

PREFIX = "retry:"   # + topic id: {"run", "at", "cause", "sig", "n", "total", "state", "due", "tried", "set", "version"}
RELEASE = "release-since"   # {"label", "at"}: the version that runs, and since when this database has known it
RELEASE_DAY = "retry-release-day"   # the day a parked topic was last put back: one a day
PROVIDER, PICTURES, FACTS, CRASH, SCRIPT = "provider", "pictures", "facts", "crash", "script"
# AGAIN: from `due` on; PARKED: after a release (or a changed set); BACK: in the queue again; OVER: yours
AGAIN, PARKED, BACK, OVER = "again", "parked", "back", "over"
PROVIDER_WAITS, PROVIDER_MOST = (timedelta(hours=1), timedelta(hours=6), timedelta(days=1)), 7
FACTS_AGAIN, FACTS_MOST = timedelta(days=7), 2
PICTURES_MOST, SCRIPT_MOST, RELEASES_MOST = 3, 3, 2
CRASH_REST = timedelta(hours=12)
OLD_DAYS = 30   # a failure older than this, from before this version, stays set aside


def failure_signature(error: str, own: tuple = ()) -> str:
    """What two failed episodes must share to be "the same failure": the exception's type
    and its message with what differs from one episode to the next taken out: the episode's own topic id and title
    (`own`), quoted text, ids and hex (a provider's request id), and numbers, except an HTTP status (429 is not 500).
    A failure with no message is only its status ("timed_out"): unrelated ones then stop the batch early, the safe
    side (b1209 L3 review F5: digits alone kept a provider fault naming each topic below the limit)."""
    text = str(error or "").strip()
    for word in own:
        if word:
            text = re.sub(re.escape(str(word)), "<topic>", text, flags=re.IGNORECASE)
    text = re.sub(r"(['\"\u2018\u201c])[^'\"\u2019\u201d]*['\"\u2019\u201d]", "<quoted>", text)
    text = re.sub(r"\b[\w-]*?[0-9a-f]{6,}[\w-]*\b", lambda m: "<id>" if re.search(r"\d", m.group())
                  and re.search(r"[a-z]", m.group(), re.IGNORECASE) else m.group(), text, flags=re.IGNORECASE)
    text = re.sub(r"\b[A-Za-z]+_[A-Za-z0-9_]*\d[A-Za-z0-9_]*\b", "<id>", text)     # run_x_1796825690, req_ab12

    def number(m: re.Match) -> str:
        before = text[max(0, m.start() - 12):m.start()].lower()
        return m.group() if re.fullmatch(r"[1-5]\d\d", m.group()) and re.search(r"(http|status|code)\W{0,3}$",
                                                                                  before) else "#"
    return re.sub(r"\d+(?:\.\d+)?", number, text).lower()


# ------------------------------------------------------------------ what is kept
def _load(db: Any, key: str) -> dict[str, Any]:
    try:
        value = json.loads(db.get_setting(key) or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def record(db: Any, topic_id: str) -> dict[str, Any]:
    return _load(db, PREFIX + topic_id)


def records(db: Any) -> dict[str, dict[str, Any]]:
    """{topic id: its record}, those that ended in the queue or for good included."""
    with db._conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ? AND value <> ''",
                            (PREFIX + "%",)).fetchall()
    out = {}
    for key, value in rows:
        try:
            row = json.loads(value)
        except ValueError:
            continue
        if isinstance(row, dict):
            out[key[len(PREFIX):]] = row
    return out


def _keep(db: Any, topic_id: str, row: dict[str, Any] | None) -> None:
    db.set_setting(PREFIX + topic_id, json.dumps(row) if row else "")


def _at(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def tomorrow(now: datetime) -> datetime:
    """The next midnight of the operator's own day: the daily run after it may take the topic."""
    from .local_time import zone
    local = now.astimezone(zone())
    return (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def release_seen(db: Any, now: datetime | None = None) -> str:
    """The version that runs ("" when it cannot be told), and since when, kept once for each new one."""
    from .release_info import release_label
    try:
        label = str(release_label() or "")
    except Exception as e:  # noqa: BLE001 - which version runs is not known: nothing counts as a new one
        log.info("The version is not known: %s", e)
        label = ""
    kept = _load(db, RELEASE)
    if not label:
        return str(kept.get("label") or "")
    if kept.get("label") != label:
        db.set_setting(RELEASE, json.dumps({"label": label, "at": (now or datetime.now(UTC)).isoformat()}))
    return label


def release_at(db: Any) -> datetime | None:
    return _at(_load(db, RELEASE).get("at"))


# ------------------------------------------------------------------ a failure
# a service that could not be reached or answered with a fault of its own, in the words of requests, urllib and sockets
_UNREACHED = re.compile(
    r"\b(ConnectionError|ConnectTimeout|ReadTimeout|Timeout|TimeoutError|ConnectionResetError|ChunkedEncodingError|"
    r"SSLError|ProxyError|gaierror)\b|HTTPS?ConnectionPool|Max retries exceeded|getaddrinfo failed|Read timed out|"
    r"\b5\d\d Server Error|\b(HTTP|status( code)?)\W{0,3}5\d\d\b|"
    r"credits are used up", re.IGNORECASE)


def cause_of(db: Any, run: dict[str, Any]) -> str:
    from .improve import classify_failure
    from .notifications import outage_of
    from .telegram_bot import INTERRUPTED_ERROR
    error = str(run.get("error") or "")
    if run.get("status") == "timed_out" or error == INTERRUPTED_ERROR:
        return CRASH
    if outage_of(db, run["run_id"]) or re.search(r"NoLicensedVoice|BudgetExceeded|CreditExhausted|RateLimited", error):
        return PROVIDER
    kind = classify_failure(error)
    if kind not in ("run.failed.guardrail", "run.failed.release_blocked") and _UNREACHED.search(error):
        return PROVIDER
    return {"provider_quota": PROVIDER, "publication_locked": PROVIDER, "missing_photos": PICTURES,
            "fact_starved": FACTS}.get(kind.rpartition(".")[2], SCRIPT)


def signature(db: Any, run: dict[str, Any]) -> str:
    topic = db.get_topic_by_id(run.get("topic_id") or "") or {}
    return failure_signature(str(run.get("error") or run.get("status")), (topic.get("id"), topic.get("title")))


def _set_of(topic_id: str) -> str:
    """The topic's usable pictures as one word, so that a changed set is known; "" when there is no readable set."""
    from .asset_pipeline import ASSETS_DIR
    from .credits import load_credits
    from .image_review import usable_photos
    try:
        photos = usable_photos(load_credits(ASSETS_DIR / topic_id)["images"])
    except Exception as e:  # noqa: BLE001 - a damaged record is no changed set
        log.info("The pictures of %s could not be read: %s", topic_id, e)
        return ""
    names = sorted(str(p.get("source_sha256") or p.get("file")) for p in photos)
    return hashlib.sha256("\n".join(names).encode()).hexdigest()[:16] if names else ""


POST_FAILED = "post-failed-run:"   # + run id: its finished video was sent, or could not be, and no platform took it


def yours_to_send(db: Any, run: dict[str, Any]) -> bool:
    """Whether this failed run has its video and only its post failed, or it waits for your choice after "It didn't
    post" (rc102). It is no failed production: the bot made its topic again, silently, as a new paid video, while
    Upload-Post had said "failed" of posts that were up, and the finished one could then no longer be sent."""
    run_id, topic = str(run.get("run_id") or ""), str(run.get("topic_id") or "")
    if db.get_setting(POST_FAILED + run_id) or db.unanswered_upload(topic) == run_id:
        return True
    if any(p["kind"] == "reel" for p in db.list_scheduled_posts(("failed",), run_id=run_id)):
        return True
    return any(p.get("status") not in ("simulated", "dry_run") and ":" not in str(p.get("channel") or "")
               and p.get("channel") not in ("dry-run", "youtube-shorts") for p in db.list_publications(run_id))


def note(db: Any, run_id: str, now: datetime | None = None) -> dict[str, Any] | None:
    """Writes down what becomes of the topic of this failed run, once for each time it failed. None: not a failure, or
    no reason is on record. The topic's own status stays with whoever set it, but for a second crash and pictures."""
    now = now or datetime.now(UTC)
    run = db.get_run(run_id) or {}
    tid = str(run.get("topic_id") or "")
    if run.get("status") not in ("failed", "timed_out") or not tid or not run.get("error") or (
            run.get("content_format") == config.LONG_RUN):
        return None
    before = record(db, tid)
    if yours_to_send(db, run):
        if before.get("run") == run_id:
            _keep(db, tid, None)   # an earlier version noted it: it is not put back by that note either
        return None
    if before.get("run") == run_id and before.get("at") == run.get("updated_at"):
        return before
    label, cause, sig = release_seen(db, now), cause_of(db, run), signature(db, run)
    n = before.get("n", 0) + 1 if before.get("cause") == cause else 1
    row: dict[str, Any] = {"run": run_id, "at": run.get("updated_at"), "cause": cause, "sig": sig, "n": n,
                           "total": before.get("total", 0) + 1, "state": AGAIN, "due": "",
                           "tried": list(before.get("tried") or [])}
    if source := db.get_setting("version-of:" + run_id):   # main.VERSION_OF_PREFIX: you asked for this new version
        row["version"] = source
    if cause == PICTURES and _voiced(run_id, run):
        row["resume"] = True
        db.set_setting(SHORT_FOR_A_LINE + tid, str(run.get("error"))[:200])   # more are looked for from tonight on
    since, failed = release_at(db), _at(run.get("updated_at"))
    old = bool(since and failed and failed < since)   # it failed before the version that runs now
    if cause == PROVIDER:
        row["due"] = (now + PROVIDER_WAITS[min(n, len(PROVIDER_WAITS)) - 1]).isoformat()
        if n > PROVIDER_MOST:
            row["state"] = OVER
    elif cause == FACTS:
        row["due"] = (now + FACTS_AGAIN).isoformat()
        if n > FACTS_MOST:
            row["state"] = OVER
    elif cause == PICTURES and n <= PICTURES_MOST and not row.get("resume") and not _ready(tid):
        row.update(state=BACK, due=tomorrow(now).isoformat())
        _put_back(db, tid, run_id)
    elif not old and (cause == CRASH and n == 1 or cause == SCRIPT and (
            n == 1 or (n < SCRIPT_MOST and sig != before.get("sig")))):
        row["due"] = tomorrow(now).isoformat()
    else:
        row["state"], row["set"] = PARKED, _set_of(tid) if cause == PICTURES else ""
        row["tried"] = [*row["tried"], "" if old else label]
        if len(row["tried"]) > RELEASES_MOST:
            row["state"] = OVER
        if (db.get_topic_by_id(tid) or {}).get("status") == "queued":   # a crash leaves its topic in the queue
            db.record_topic_status(tid, "failed", run_id=run_id)
    _keep(db, tid, row)
    log.info("Topic %s after %s: %s, %s %s.", tid, run_id, cause, row["state"], row["due"])
    return row


def _voiced(run_id: str, run: dict[str, Any]) -> bool:
    """Whether the run has its script and its voice: only its pictures are missing."""
    from . import config
    from .resume_points import reached
    return {"script", "voiceover"} <= set(reached(config.OUTPUT_DIR / run_id, run))


def _ready(topic_id: str) -> bool:
    from .topic_intake import pictures
    return pictures(topic_id).pictures_ready


# a run of the topic that is being made, or in your hands, or on its way out: the topic is not made beside it
_FREE = ("NOT EXISTS (SELECT 1 FROM runs WHERE topic_id = topics.id AND status IN ('producing', 'pending_approval', "
            "'approved', 'scheduled', 'publishing', 'publish_unknown'))")


def _put_back(db: Any, topic_id: str, run_id: str) -> bool:
    """The topic back in the queue, only while it stands where this failed run left it: never a published, booked or
    dropped one (db.requeue_topic would take them), nor one another run has now."""
    from .db import _now
    with db._conn() as conn:
        done = conn.execute("UPDATE topics SET status = 'queued', updated_at = ? WHERE id = ? AND last_run_id = ? AND "
                            f"status IN ('failed', 'fact_starved') AND {_FREE} AND NOT {db._choice_holds()}",
                            (_now(), topic_id, run_id)).rowcount
    return bool(done)


# ------------------------------------------------------------------ and again
def sweep(db: Any, now: datetime | None = None) -> None:
    """Notes every failure nothing has noted: a crash, a run stopped from outside, those from before this version. A
    record whose topic went on (made, or put back by you) ends."""
    now = now or datetime.now(UTC)
    release_seen(db, now)
    with db._conn() as conn:
        rows = [tuple(r) for r in conn.execute(
            "SELECT r.run_id, t.status, r.updated_at FROM runs r JOIN topics t ON t.last_run_id = r.run_id WHERE "
            "r.status IN ('failed', 'timed_out') AND COALESCE(r.content_format, '') <> 'deep_dive' AND "
            "t.status IN ('failed', 'fact_starved', 'queued') AND r.updated_at >= ?",
            ((now - timedelta(days=OLD_DAYS)).isoformat(),))]
    for run_id, status, _ in rows:
        run = db.get_run(run_id) or {}
        if status != "queued" or cause_of(db, run) in (CRASH, PROVIDER):   # else you put it back before it was noted
            note(db, run_id, now)
    for tid, row in records(db).items():
        topic = db.get_topic_by_id(tid) or {}
        last = db.get_run(topic.get("last_run_id") or "") or {}
        # its last run tells, the noted one too when that went on (resumed, it reached your review or you cancelled it)
        if not topic or topic.get("status") in ("published", "scheduled", "archived", "rejected", "approved",
                                                "cancelled") or (
                last.get("status") not in ("producing", "failed", "timed_out", "waiting_research", None)) or (
                topic["status"] == "queued" and (row["state"] in (PARKED, OVER) or (
                    row["state"] == AGAIN and row["cause"] in (SCRIPT, FACTS, PICTURES)))):
            _keep(db, tid, None)


def due_again(db: Any, now: datetime | None = None) -> list[str]:
    """Puts back in the queue what is due now. A run that goes on in place, or a new version you asked for, is started
    by autopilot.next_start (`direct`). At most one parked topic a day after a release. Returns the topics."""
    now, out = now or datetime.now(UTC), []
    day = tomorrow(now).date().isoformat()
    for tid, row in sorted(records(db).items(), key=lambda x: str(x[1].get("at"))):
        if row.get("version") or row.get("resume") or db.outage_hold(tid) == row["run"]:
            continue
        if yours_to_send(db, db.get_run(row["run"]) or {}):
            continue
        due, parked = is_due(db, tid, row, now), row["state"] == PARKED
        if not due or (parked and db.get_setting(RELEASE_DAY) == day):
            continue
        if (db.get_topic_by_id(tid) or {}).get("status") != "queued" and not _put_back(db, tid, row["run"]):
            continue
        if parked:
            db.set_setting(RELEASE_DAY, day)
        _keep(db, tid, {**row, "state": BACK, "due": ""})
        log.info("Topic %s is back in the queue (%s).", tid, "after a release" if parked else row["cause"])
        out.append(tid)
    return out


def is_due(db: Any, topic_id: str, row: dict[str, Any], now: datetime) -> bool:
    if row["state"] == AGAIN:
        due = _at(row.get("due"))
        return due is not None and due <= now
    if row["state"] != PARKED:
        return False
    label = release_seen(db, now)
    if label and label not in row["tried"] and (not row.get("resume") or _ready(topic_id)):
        return True
    return bool(row.get("set")) and _set_of(topic_id) not in ("", row["set"]) and _ready(topic_id)


def direct(db: Any, now: datetime) -> dict[str, Any] | None:
    """The one start that names its run: a run that kept its work goes on, or the new version you asked for is made
    again. {"topic", "resume"} or {"topic", "version"}. Only while that run stands as it failed, and nothing of its
    topic is in your hands: never one you cancelled, nor beside an open review."""
    for tid, row in sorted(records(db).items(), key=lambda x: str(x[1].get("at"))):
        held = bool(row.get("resume")) or db.outage_hold(tid) == row["run"]
        if not (held or row.get("version")) or not is_due(db, tid, row, now) or not _stands(db, tid, row["run"]):
            continue
        if (db.get_topic_by_id(tid) or {}).get("hold"):   # an editorial hold: nothing of the topic goes on by itself
            continue
        return {"topic": tid, **({"resume": row["run"]} if held else {"version": row["version"]})}
    return None


def _stands(db: Any, topic_id: str, run_id: str) -> bool:
    with db._conn() as conn:
        return conn.execute("SELECT 1 FROM topics JOIN runs r ON r.run_id = topics.last_run_id WHERE topics.id = ? AND "
                            "r.run_id = ? AND r.status IN ('failed', 'timed_out') AND topics.status IN "
                            f"('failed', 'fact_starved', 'queued') AND {_FREE}", (topic_id, run_id)).fetchone(
                            ) is not None


def give_up(db: Any, topic_id: str) -> None:
    """The start of its run was refused: it is yours now."""
    if row := record(db, topic_id):
        _keep(db, topic_id, {**row, "state": OVER})


def _own_time(db: Any, topic_id: str, row: dict[str, Any]) -> bool:
    """A run that goes on in place, or your new version: it keeps its own time, whatever you do with the topic."""
    return bool(row.get("resume") or row.get("version") or db.outage_hold(topic_id) == row.get("run"))


def rest_until(db: Any, topic_id: str) -> tuple[datetime, str, bool] | None:
    """(until when this queued topic goes last because its run stopped, the cause, whether to_front ends that), or
    None. Only where the bot works by itself: nowhere else does it wait."""
    from .autopilot import active
    if topic_id not in resting(db) or not active(db):
        return None
    row = record(db, topic_id)
    due = _at(row.get("due"))
    return (due, str(row["cause"]), not _own_time(db, topic_id, row)) if due else None


def to_front(db: Any, topic_id: str) -> bool:
    """Move to the front, your tap: it is taken next, also when its run has just stopped. bump_topic drops what was
    noted of that run, and the next look (sweep) noted it anew: the topic went last again within ten minutes."""
    before = record(db, topic_id)
    if not db.bump_topic(topic_id):
        return False
    wanted_now(db, topic_id, before)
    return True


def wanted_now(db: Any, topic_id: str, before: dict[str, Any] | None = None) -> None:
    """You want this topic now: it no longer waits for its next try. What its failures were stays counted (`before`: as
    noted until now); a crash nothing has noted yet counts as noted."""
    row = before or record(db, topic_id)
    if not row:
        run = db.get_run((db.get_topic_by_id(topic_id) or {}).get("last_run_id") or "") or {}
        if run.get("status") not in ("failed", "timed_out") or not run.get("error") or yours_to_send(db, run):
            return
        if (cause := cause_of(db, run)) not in (CRASH, PROVIDER):   # sweep notes no other of a queued topic
            return
        row = {"run": run["run_id"], "at": run.get("updated_at"), "cause": cause, "sig": signature(db, run), "n": 1,
               "total": 1, "state": AGAIN, "tried": []}
    if row.get("state") in (AGAIN, BACK) and not _own_time(db, topic_id, row):
        _keep(db, topic_id, {**row, "state": BACK, "due": ""})


def leave(db: Any, topic_id: str) -> bool:
    """You leave this one: the bot does not try it again, also when it had put it back; Queue has it under Set aside."""
    row = record(db, topic_id)
    if not row or row["state"] == OVER:
        return False
    topic = db.get_topic_by_id(topic_id) or {}
    if topic.get("status") == "queued" and topic.get("last_run_id") == row["run"]:
        db.record_topic_status(topic_id, "failed", run_id=row["run"])
    _keep(db, topic_id, {**row, "state": OVER})
    return True


def resting(db: Any, now: datetime | None = None) -> set[str]:
    """The queued topics that wait for another day: the queue takes them last (db.ranked_topics)."""
    now = now or datetime.now(UTC)
    return {tid for tid, row in records(db).items()
            if row.get("state") in (AGAIN, BACK) and (due := _at(row.get("due"))) and due > now}


def just_crashed(db: Any, now: datetime | None = None) -> set[str]:
    """The queued topics whose last run crashed or ran out of time within CRASH_REST: where the bot does not work by
    itself nothing is noted (`resting`), and the next video was the same topic again."""
    from .telegram_bot import INTERRUPTED_ERROR
    with db._conn() as conn:
        return {r[0] for r in conn.execute(
            "SELECT t.id FROM topics t JOIN runs r ON r.run_id = t.last_run_id WHERE t.status = 'queued' AND "
            "r.updated_at >= ? AND (r.status = 'timed_out' OR (r.status = 'failed' AND r.error = ?))",
            (((now or datetime.now(UTC)) - CRASH_REST).isoformat(), INTERRUPTED_ERROR))}


def words(db: Any, topic_id: str, row: dict[str, Any] | None = None) -> str:
    """What the bot does about it, as one sentence; "" when it is yours."""
    from .local_time import show
    row = row or record(db, topic_id)
    state, due = row.get("state"), _at(row.get("due"))
    # only a start by itself goes on with these
    if row.get("version") or row.get("resume") or db.outage_hold(topic_id) == row.get("run", ""):
        from .autopilot import uncapped
        if uncapped():
            return ""
    if state == PARKED:
        return ("The bot tries it again when its pictures have changed, or after the next version."
                if row.get("set") else "The bot tries it again after the next version.")
    if state == AGAIN and due:
        when = show(due.timestamp(), "%a %d %b" if row["cause"] in (SCRIPT, CRASH, FACTS) else "%a %d %b %H:%M %Z")
        return f"The bot tries it again by itself, from {when} on."
    if state == BACK:
        if row["cause"] != PICTURES:
            return "It is back in the queue."
        return ("It is back in the queue; its pictures are ready." if _ready(topic_id)
                else "It is back in the queue and waits for more pictures.")
    return ""
