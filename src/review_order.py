"""The one order of the reviews that wait for you, and so their numbers: the newest is 1 (operator, 2026-12-25).

The open review, the Reviews list, /reviews N, Home and the pinned card all count from here, so a number never differs
between two of them. "Newest" is when the review first came (its row in `approvals`, which a review opened again or a
corrected caption keeps); a new version is a run of its own and counts as new. A review that closed undecided is not
counted any more: it stands under Older reviews. What a button opens is always the run it was drawn for, never a
number."""

import time
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Waiting:
    run_id: str
    number: int  # 1 is the newest
    closes: float | None  # when it closes; None: not known, or past


def reviews(db, now: float | None = None) -> list[Waiting]:
    """Every review that waits for a decision, the newest first."""
    now = time.time() if now is None else now
    out = []
    for n, (run_id, expires) in enumerate(db.waiting_reviews(), 1):
        try:
            closes = float(expires)
        except (TypeError, ValueError):
            closes = 0.0
        out.append(Waiting(run_id, n, closes if closes > now and not stays_open(db, run_id, now) else None))
    return out


def stays_open(db, run_id: str, now: float | None = None) -> datetime | None:
    """Until when this review is renewed by itself (stock.to_renew), or None: while videos are kept ahead its closing
    time closes nothing, so no page names it as one (rc103: "Decide by Tue 10:30" passed and nothing happened)."""
    from . import recovery, stock

    made = recovery._at((db.get_run(run_id) or {}).get("created_at"))
    until = made + stock.KEEP if made and stock.target(db) else None
    return until if until and until.timestamp() > (time.time() if now is None else now) + 86400 else None


def soonest(waiting: list[Waiting]) -> Waiting | None:
    """The review that closes first."""
    return min((w for w in waiting if w.closes), key=lambda w: (w.closes, w.number), default=None)


def closes_first(db, waiting: list[Waiting]) -> str:
    """ "Closes first: 3 · Aswan · Sat 06:49" while an older review runs out before number 1 does, else ""."""
    from .local_time import show

    first = soonest(waiting)
    if not first or first.number == 1:
        return ""
    return f"Closes first: {first.number} · {db.run_name_within(first.run_id, 24)} · {show(first.closes, '%a %H:%M')}"
