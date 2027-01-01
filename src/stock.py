"""A stock of finished videos (rc98): while fewer than `target` are ahead, the next run starts by itself; when they are,
the daily run rests. Ahead: the reviews that wait for you and the approved Reels that have not gone out.

You approve several at once and each takes the next free slot, so a failed run or a day off empties none. What is made
next is unlike what is ahead, in region and theme, and of the sensitive ones only a few stand there at a time
(db.ranked_topics asks `worst`). A review does not run out while it waits: before it closes the daemon records it anew,
which also puts it to the release's checks again, until it is KEEP old.

Nothing here decides, books or posts: every video waits for your approval (tests/test_rc98_autopilot_guard.py)."""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from . import recovery

log = logging.getLogger(__name__)

TARGET = "stock-target"   # how many ahead: one of TARGETS ("": DEFAULT)
TARGETS, DEFAULT = (0, 3, 5, 8), 5   # rc104: a week of Reels, less what a bad day takes; 8 are out before KEEP
KEEP = timedelta(days=14)        # a video older than this is not offered again
RENEW = timedelta(minutes=90)    # before the reminder, an hour before a review closes, would ring
BOOKED_IN = timedelta(hours=1)   # an approval is booked after its Undo time: until then it is ahead without a booking
PASSED = "stock-passed"     # {run: {"ok": could it be approved at the last look, "since": when no answer began}}
NO_ANSWER = ("Release checks unavailable", "Posting held")   # review_evidence.hold, also while it is recorded anew
UNKNOWN_FOR = timedelta(minutes=30)
BLOCKED_ENOUGH = 2          # finished videos in a row that the checks blocked: no more are made on top of the daily one


def target(db: Any) -> int:
    """How many are kept ahead; 0: the stock is off, one run a day as before."""
    from . import autopilot
    if not autopilot.active(db):
        return 0
    try:
        kept = int(db.get_setting(TARGET) or DEFAULT) if db.get_setting(TARGET) != "0" else 0
    except (TypeError, ValueError):
        return DEFAULT
    return kept if kept in TARGETS else DEFAULT


def set_target(db: Any, words: str) -> None:
    if words.isdecimal() and int(words) in TARGETS:
        db.set_setting(TARGET, words)


UNREAD = "It could not be read"


def hold(db: Any, run_id: str) -> str:
    """Why its review cannot be approved as it stands, "" when it can: the review page's own answer."""
    from .review_evidence import ReviewEvidence
    try:
        return ReviewEvidence.load(db, run_id).hold
    except Exception as e:  # noqa: BLE001 - one that cannot be read is no video ahead
        log.warning("The review of %s could not be read: %s", run_id, e)
        return UNREAD


def _of_before(why: str) -> bool:
    """Held only until it is recorded anew by this version, which `to_renew` brings."""
    from .review_evidence import MADE_BEFORE_HOLD
    return why == MADE_BEFORE_HOLD


def _not_known(why: str) -> bool:
    """No answer of the checks: while a review is recorded anew its page reads so for a moment (round 3, 3a)."""
    return why == UNREAD or why.startswith(NO_ANSWER)


def counts(db: Any, run_id: str, now: datetime | None = None, kept: dict[str, Any] | None = None) -> tuple[bool, str]:
    """(whether this review could be approved, why not). Without an answer the last known one stands for UNKNOWN_FOR
    from when `look` first saw none; a review not looked at yet passed when it was made."""
    why = hold(db, run_id)
    if not _not_known(why):
        return not why or _of_before(why), why
    row = (recovery._load(db, PASSED) if kept is None else kept).get(run_id)
    row = row if isinstance(row, dict) else {"ok": True}
    since = recovery._at(row.get("since"))
    lasts = since is not None and (now or datetime.now(UTC)) - since > UNKNOWN_FOR
    return bool(row.get("ok")) and not lasts, why


def ahead(db: Any, checked: bool = True) -> tuple[list[str], list[str]]:
    """(the runs that wait for your review and could be approved, those approved that have not gone out: booked, or
    decided on within BOOKED_IN), documentaries left out. Neither a review a check blocks nor an approval that never
    got its slot is a video ahead: production would rest beside them. `checked`: False leaves the checks' answer
    out, which reads files."""
    kept = recovery._load(db, PASSED) if checked else {}
    waiting = {run for run, _ in db.waiting_reviews() if not checked or counts(db, run, None, kept)[0]}
    lately = (datetime.now(UTC) - BOOKED_IN).isoformat()
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, status FROM runs WHERE COALESCE(content_format, '') <> 'deep_dive' AND "
                            "status IN ('pending_approval', 'approved', 'scheduled')").fetchall()
        booked = {r[0] for r in conn.execute("SELECT run_id FROM scheduled_posts WHERE kind = 'reel' AND status IN "
                                             "('pending', 'posting')")}   # a held one is no video ahead
        decided = {r[0] for r in conn.execute("SELECT run_id FROM approvals WHERE decision = 'approved' AND "
                                              "decision_timestamp >= ?", (lately,))}
    return ([r for r, status in rows if status == "pending_approval" and r in waiting],
            [r for r, status in rows if r in booked or r in decided])


def count(db: Any) -> int:
    return sum(map(len, ahead(db)))


def full(db: Any) -> bool:
    """Whether so many are ahead that no run is wanted, the daily one included."""
    most = target(db)
    return bool(most) and count(db) >= most


def wanted(db: Any) -> bool:
    return count(db) < target(db)


def batch_ahead(db: Any) -> bool:
    """Whether so many videos can be approved or are booked that /produce waits for your decision before it makes
    another (rc104): the chosen number, DEFAULT where none are made ahead. A review a check blocks is not one: it feeds
    no day, and `none_passes` is the brake on those."""
    return count(db) >= (target(db) or DEFAULT)


def none_passes(db: Any) -> str:
    """Why no further video is made on top of the daily run, "" when nothing says so: the checks blocked each of the
    newest BLOCKED_ENOUGH finished Reels, so the next one would most likely be paid for and blocked too. One that you
    can approve after a step of yours passed; one you rejected says nothing of the checks; one without an answer yet
    does not count. A Reel that passes, or your decision on these, ends it."""
    from .review_state import yours
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT run_id, status FROM runs WHERE COALESCE(content_format, '') <> 'deep_dive' AND status IN "
            "('pending_approval', 'approved', 'scheduled', 'published', 'simulated') ORDER BY created_at DESC, "
            "rowid DESC").fetchall()  # closed and unclassified rows do not use up the two outcomes
    mine, blocked = set(yours(db)), 0
    waiting = {run for run, _ in db.waiting_reviews()}
    for run_id, status in rows:
        if status == "pending_approval" and run_id not in waiting:   # closed undecided
            continue
        if status != "pending_approval" or run_id in mine:
            return ""
        passes, why = counts(db, run_id)
        if passes:
            return ""
        blocked += not _not_known(why)
        if blocked >= BLOCKED_ENOUGH:
            return f"the checks blocked each of the last {BLOCKED_ENOUGH} videos; look at why, or reject them"
    return ""


def worst(db: Any) -> tuple[set[str], set[str], bool]:
    """(the regions, the themes of what is ahead, whether no further sensitive topic should join it): what
    db.ranked_topics takes last, below your own order. Empty while the stock is off."""
    most = target(db)
    if not most:
        return set(), set(), False
    ids = [(db.get_run(run) or {}).get("topic_id") or "" for runs in ahead(db, checked=False) for run in runs]
    topics = [t for i in ids if (t := db.get_topic_by_id(i))]
    return ({str(t.get("region_group") or "").casefold() for t in topics} - {"", "unclassified"},
            {str(t.get("sub_theme") or "").casefold().strip() for t in topics} - {""},
            sum(bool(t.get("sensitivity")) for t in topics) >= most // 2)


def to_renew(db: Any, now: datetime | None = None) -> list[str]:
    """The reviews to be recorded anew: those that would close within RENEW, and those an earlier version recorded,
    which cannot be approved until it has succeeded; documentaries too. Never of a video older than KEEP."""
    now = now or datetime.now(UTC)
    if not target(db):
        return []
    out: list[str] = []
    for run_id, closes in db.waiting_reviews():
        run = db.get_run(run_id) or {}
        made = recovery._at(run.get("created_at"))
        try:
            left = float(closes) - now.timestamp()
        except (TypeError, ValueError):
            continue
        if left <= 0 or not made or now - made > KEEP:
            continue
        if left <= RENEW.total_seconds() or _of_before(hold(db, run_id)):
            out.append(run_id)
    return out


def look(db: Any, now: datetime | None = None) -> None:
    """Keeps what each waiting review's checks said, and since when they give no answer (`counts`). Nothing is sent: how
    a review stands is on the pinned card (review_state, notice_conditions), in one line (rc99)."""
    if not target(db):
        return
    now = now or datetime.now(UTC)
    before, after = recovery._load(db, PASSED), {}
    for run_id, _ in db.waiting_reviews():
        passes, why = counts(db, run_id, now, before)
        after[run_id] = {"ok": passes}
        if _not_known(why):
            was = before.get(run_id)
            since = was.get("since") if isinstance(was, dict) else None
            after[run_id]["since"] = since or now.isoformat()
    if after != before:
        db.set_setting(PASSED, json.dumps(after))


def line(db: Any) -> str:
    """How the stock stands, "" while it is off."""
    most = target(db)
    if not most:
        return ""
    from .review_state import yours
    waiting, booked = ahead(db)
    # rc103: the day's message said "Waits for you: 1" and, below, "0 wait for you": this counts what can be approved
    from .control import is_paused, making_paused
    suffix = " · making paused" if making_paused(db) and not is_paused(db) else ""
    step = sum(run not in waiting and (db.get_run(run) or {}).get("content_format") != "deep_dive" for run in yours(db))
    return (f"📦 {len(waiting) + len(booked)} of {most} videos ahead: {len(waiting)} can be approved now, "
            f"{len(booked)} booked" + (f"; {step} more after a step of yours" if step else "") + suffix)
