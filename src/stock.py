"""A stock of finished videos (rc98): while fewer than `target` are ahead, the next run starts by itself; when they are,
the daily run rests. Ahead: the reviews that wait for you and the approved Reels that have not gone out.

You approve several at once and each takes the next free slot, so a failed run or a day off empties none. What is made
next is unlike what is ahead, in region and theme, and of the sensitive ones only a few stand there at a time
(db.ranked_topics asks `worst`). A review does not run out while it waits: before it closes the daemon records it anew,
which also puts it to the release's checks again, until it is KEEP old.

Nothing here decides, books or posts: every video waits for your approval (tests/test_rc98_autopilot_guard.py)."""
from __future__ import annotations

import html
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import recovery

log = logging.getLogger(__name__)

TARGET = "stock-target"   # how many ahead: one of TARGETS ("": DEFAULT)
TARGETS, DEFAULT = (0, 3), 3
KEEP = timedelta(days=14)        # a video older than this is not offered again
RENEW = timedelta(minutes=90)    # before the reminder, an hour before a review closes, would ring
BOOKED_IN = timedelta(hours=1)   # an approval is booked after its Undo time: until then it is ahead without a booking
RENEWED = "stock-renewed"   # {run: the version that recorded it anew}
PASSED = "stock-passed"     # {run: whether it could be approved at the last look}
BLOCKED = "review-blocked:"   # + run: its message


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


def ahead(db: Any) -> tuple[list[str], list[str]]:
    """(the runs that wait for your review and could be approved, those approved that have not gone out: booked, or
    decided on within BOOKED_IN), documentaries left out. Neither a review a check blocks nor an approval that never
    got its slot is a video ahead: production would rest beside them."""
    waiting = {run for run, _ in db.waiting_reviews() if not (why := hold(db, run)) or _of_before(why)}
    lately = (datetime.now(UTC) - BOOKED_IN).isoformat()
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, status FROM runs WHERE COALESCE(content_format, '') <> 'deep-dive' AND "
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


def worst(db: Any) -> tuple[set[str], set[str], bool]:
    """(the regions, the themes of what is ahead, whether no further sensitive topic should join it): what
    db.ranked_topics takes last, below your own order. Empty while the stock is off."""
    most = target(db)
    if not most:
        return set(), set(), False
    ids = [(db.get_run(run) or {}).get("topic_id") or "" for runs in ahead(db) for run in runs]
    topics = [t for i in ids if (t := db.get_topic_by_id(i))]
    return ({str(t.get("region_group") or "").casefold() for t in topics} - {"", "unclassified"},
            {str(t.get("sub_theme") or "").casefold().strip() for t in topics} - {""},
            sum(bool(t.get("sensitivity")) for t in topics) >= most // 2)


def to_renew(db: Any, now: datetime | None = None) -> list[str]:
    """The reviews to be recorded anew: those that would close within RENEW, and once for each version those the one
    before recorded, which cannot be approved until then. Never of a video older than KEEP."""
    now = now or datetime.now(UTC)
    if not target(db):
        return []
    out: list[str] = []
    kept, label = recovery._load(db, RENEWED), recovery.release_seen(db, now)
    waiting = db.waiting_reviews()
    for run_id, closes in waiting:
        run = db.get_run(run_id) or {}
        made = recovery._at(run.get("created_at"))
        try:
            left = float(closes) - now.timestamp()
        except (TypeError, ValueError):
            continue
        if run.get("content_format") == "deep-dive" or left <= 0 or not made or now - made > KEEP:
            continue
        before = kept.get(run_id) != label and _of_before(hold(db, run_id))
        if left <= RENEW.total_seconds() or before:
            out.append(run_id)
    if any(kept.get(r) != label for r in out):
        db.set_setting(RENEWED, json.dumps({**{r: v for r, v in kept.items() if r in dict(waiting)},
                                            **dict.fromkeys(out, label)}))
    return out


def say_blocked(db: Any, notify: Callable[..., Any]) -> None:
    """Rings once for a finished video that could be approved and no longer can: the release's checks said yes when it
    was made and say no now. One that was blocked from the start has its own message. It goes when it passes or is
    decided."""
    from . import notifications
    if not target(db):
        return
    before, now = recovery._load(db, PASSED), {}
    for run_id, _ in db.waiting_reviews():
        why = hold(db, run_id)
        # not known now, or another run of its topic took its place: nothing about it to ring for
        still = _of_before(why) or why == UNREAD or why.startswith("Its topic was made again")
        now[run_id] = before.get(run_id, False) if still else not why
        if not why:
            notifications.resolve(db, BLOCKED + run_id)
        elif before.get(run_id) and not now[run_id]:
            notifications.say(
                notify, f"🚫 <b>A finished video can no longer be posted</b>\n\n{html.escape(db.run_name(run_id))}: "
                f"{html.escape(why, quote=False)}. Open it and tap New version, or reject it.", group="needs",
                section="needs", key=BLOCKED + run_id, run=run_id, matter=why,
                actions=[{"text": "🔄 Make a new version", "callback_data": f"rvshow:{db.run_key(run_id)}"}])
    for run_id in set(before) - set(now):
        notifications.resolve(db, BLOCKED + run_id)
    if now != before:
        db.set_setting(PASSED, json.dumps(now))


def line(db: Any) -> str:
    """How the stock stands, "" while it is off."""
    most = target(db)
    if not most:
        return ""
    waiting, booked = ahead(db)
    waits = "waits" if len(waiting) == 1 else "wait"
    return (f"📦 {len(waiting) + len(booked)} of {most} videos ahead: {len(waiting)} {waits} for you, "
            f"{len(booked)} booked")
