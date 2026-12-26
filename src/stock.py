"""A stock of finished videos (rc98): while fewer than `target` are ahead, the next run starts by itself; when they are,
the daily run rests. Ahead: the reviews that wait for you and the approved Reels that have not gone out.

You approve several at once and each takes the next free slot, so a failed run or a day off empties none. What is made
next is unlike what is ahead, in region and theme, and of the sensitive ones only a few stand there at a time
(db.ranked_topics asks `worst`). A review does not run out while it waits: before it closes the daemon records it anew,
which also puts it to the release's checks again, until it is KEEP old.

Nothing here decides, books or posts: every video waits for your approval (tests/test_rc98_autopilot_guard.py)."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from . import recovery

log = logging.getLogger(__name__)

TARGET = "stock-target"   # how many ahead: one of TARGETS ("": DEFAULT)
TARGETS, DEFAULT = (0, 3, 5), 3
KEEP = timedelta(days=14)        # a video older than this is not offered again
RENEW = timedelta(minutes=90)    # before the reminder, an hour before a review closes, would ring
NOT_OUT = ("approved", "scheduled")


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


def ahead(db: Any) -> tuple[list[str], list[str]]:
    """(the runs that wait for your review, those approved that have not gone out), documentaries left out."""
    waiting = {run for run, _ in db.waiting_reviews()}
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, status FROM runs WHERE COALESCE(content_format, '') <> 'deep-dive' AND "
                            "status IN ('pending_approval', 'approved', 'scheduled')").fetchall()
        booked = {r[0] for r in conn.execute("SELECT run_id FROM scheduled_posts WHERE kind = 'reel' AND status IN "
                                             "('pending', 'posting')")}   # a held one is no video ahead
    return ([r for r, status in rows if status == "pending_approval" and r in waiting],
            [r for r, status in rows if status == "approved" or (status == "scheduled" and r in booked)])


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
    """The reviews that would close within RENEW, of videos not older than KEEP: they are to be recorded anew."""
    now = now or datetime.now(UTC)
    if not target(db):
        return []
    out = []
    for run_id, closes in db.waiting_reviews():
        run = db.get_run(run_id) or {}
        made = recovery._at(run.get("created_at"))
        try:
            left = float(closes) - now.timestamp()
        except (TypeError, ValueError):
            continue
        if run.get("content_format") != "deep-dive" and 0 < left <= RENEW.total_seconds() and (
                made and now - made <= KEEP):
            out.append(run_id)
    return out


def line(db: Any) -> str:
    """How the stock stands, "" while it is off."""
    most = target(db)
    if not most:
        return ""
    waiting, booked = ahead(db)
    waits = "waits" if len(waiting) == 1 else "wait"
    return (f"📦 {len(waiting) + len(booked)} of {most} videos ahead: {len(waiting)} {waits} for you, "
            f"{len(booked)} booked")
