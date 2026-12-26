"""💽 Storage (rc93): how much room the disk has, how long it lasts at the pace measured here, and what the bot frees by
itself. Nothing is deleted from this page: src/retention.py frees old working files before each run, by its own rules.

The free space is written down once a day (`note`), so the pace is this computer's own, whatever else fills it."""

from __future__ import annotations

import json
import logging
import shutil
import time
from datetime import timedelta
from typing import Any, NamedTuple

from . import config

log = logging.getLogger(__name__)
KEY = "disk-free-by-day"  # {"2026-12-25": gigabytes free}, the last KEEP days
KEEP = 21
LEAST_DAYS = 5  # fewer days say nothing about a pace
STOP_GB = 5.0  # under this no run starts (ops.PreFlightHealthChecker)
LOW_GB = 10.0  # said from here down, and until OVER_GB are free again
OVER_GB = 12.0
LOW_DAYS = 14  # or when the room ends within so many days
OVER_DAYS = 18
CONDITION = "cond:disk"


class Room(NamedTuple):
    free: float  # gigabytes
    total: float
    pace: float | None  # gigabytes a day it loses; None: not known, or it does not shrink
    days: int | None  # until runs stop, at that pace


def _today(now: float) -> str:
    from .local_time import show

    return show(now, "%Y-%m-%d")


def _measured() -> tuple[float, float] | None:
    try:
        disk = shutil.disk_usage(str(config.BASE_DIR))
    except OSError as e:
        log.warning("The disk's free space could not be read: %s", e)
        return None
    return disk.free / 1024**3, disk.total / 1024**3


def _kept(db) -> dict[str, float]:
    try:
        kept = json.loads(db.get_setting(KEY) or "{}")
        return {str(k): float(v) for k, v in kept.items()}
    except (TypeError, ValueError, AttributeError):
        return {}


def note(db, now: float | None = None) -> None:
    """Writes today's free space down, once a day."""
    now = time.time() if now is None else now
    kept, day = _kept(db), _today(now)
    if day in kept:
        return
    found = _measured()
    if found:
        kept[day] = round(found[0], 2)
        db.set_setting(KEY, json.dumps(dict(sorted(kept.items())[-KEEP:])))


def room(db, now: float | None = None) -> Room | None:
    """The disk now, and how long it lasts: the pace is the middle one of the day-to-day changes' line, so one large
    clean-up or copy does not decide it."""
    from datetime import date
    from statistics import median

    found = _measured()
    if not found:
        return None
    free, total = found
    now = time.time() if now is None else now
    kept = {**_kept(db), _today(now): free}
    points = [(date.fromisoformat(d), gb) for d, gb in sorted(kept.items())]
    points = [(d, gb) for d, gb in points if d >= points[-1][0] - timedelta(days=KEEP)]
    pace = None
    if len(points) >= LEAST_DAYS:
        slopes = [(a[1] - b[1]) / (b[0] - a[0]).days for k, a in enumerate(points) for b in points[k + 1 :]]
        pace = median(slopes)
    if pace is None or pace < 0.05:
        return Room(free, total, None, None)
    return Room(free, total, pace, max(0, int((free - STOP_GB) / pace)))


def gb(value: float) -> str:
    return f"{value:.1f} GB" if value < 20 else f"{value:.0f} GB"


def _lasts(r: Room) -> str:
    if r.free < STOP_GB:
        return "no new video is made until there is room"
    if r.days is None:
        return f"new videos stop below {STOP_GB:g} GB"
    return f"at this pace new videos stop in about {r.days} day{'' if r.days == 1 else 's'}"


def is_low(db, r: Room) -> bool:
    from .notifications import has_open

    said = has_open(db, CONDITION)
    return r.free < (OVER_GB if said else LOW_GB) or (
        r.days is not None and r.days <= (OVER_DAYS if said else LOW_DAYS)
    )


def warning(db) -> str:
    """Home's and Status' line while the disk fills up, else ""."""
    r = room(db)
    return f"💽 <b>{gb(r.free)} free</b>: {_lasts(r)}" if r and is_low(db, r) else ""


def condition(db) -> list[dict[str, Any]]:
    """The one message about the disk: it rings when it is low, and once more when new videos stop."""
    note(db)
    r = room(db)
    if r is None:
        return [{"key": CONDITION, "keep": True}]
    if not is_low(db, r):
        return []
    stopped = r.free < STOP_GB
    lasts = _lasts(r)
    return [
        {
            "key": CONDITION,
            "section": "needs",
            "emoji": "💽",
            "title": "The disk is full" if stopped else "The disk is filling up",
            "subject": "",
            "body": lasts[:1].upper() + lasts[1:] + ". Storage says what is kept and what goes by itself.",
            "count": 1,
            "matter": ["low"] + ["stopped"] * stopped,
            "actions": [{"text": "💽 Storage", "callback_data": "v2.storage:"}],
        }
    ]


def screen(db) -> tuple[str, list[list[dict[str, str]]]]:
    r = room(db)
    if r is None:
        return "💽 <b>Storage</b>\n\n⚠️ The disk's free space could not be read just now.", []
    lines = ["💽 <b>Storage</b>", f"{gb(r.free)} free of {gb(r.total)}", ""]
    mark = "⛔" if r.free < STOP_GB else "⚠️" if is_low(db, r) else "✅"
    lasts = _lasts(r)
    room_ = "Enough room. " if mark == "✅" and r.days is None else ""
    lines.append(
        f"{mark} {room_}{lasts[:1].upper() + lasts[1:]}."
        + (f" It loses about {r.pace:.1f} GB a day." if r.pace else "")
    )
    if r.pace is None:
        lines.append(
            "It is not getting fuller."
            if len(_kept(db)) >= LEAST_DAYS
            else "How long the room lasts is known after a few days."
        )
    lines += [
        "",
        "<b>Goes by itself</b>",
        "Most working files of a video that is over (posted, rejected or failed), a week later. What a new version "
        "could still use stays.",
        "",
        "<b>Always kept</b>",
        "Every finished video, its voice, music, cover, pictures, credits and rights records, and all of a video "
        "that is booked, waits for you or is being made.",
    ]
    return "\n".join(lines), []
