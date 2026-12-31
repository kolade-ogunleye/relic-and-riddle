"""One Commons backoff for the renderer, photo fetcher and background worker."""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
BUSY = "commons-busy"
SWITCH = "commons-pictures-paused"
DELAYS = (10 * 60, 30 * 60, 2 * 3600)
WORKER_LIMIT = len(DELAYS)
WORKER_DAY = "day-worker"
WORKER = ContextVar("picture_search_attempt", default="")
# One CLI or Telegram request, including licence checks and the museum fallback. None outside a fetch.
SKIPPED: ContextVar[bool | None] = ContextVar("picture_search_skipped", default=None)
PAUSE_LINE = "Commons picture search interrupted"
PAUSED = "Picture searches are paused. Resume them under Work by itself. Your saved photos are still available."
HOST = "commons.wikimedia.org"


# A missing individual category or image leaves alternatives available on this pass.
REPORTED: ContextVar[bool | None] = ContextVar("picture_search_reported", default=None)


def incomplete() -> None:
    """Flush evidence before more work so a killed child cannot look like a completed empty search."""
    if SKIPPED.get() is False and not REPORTED.get():
        if REPORTED.get() is not None:
            REPORTED.set(True)
        print(PAUSE_LINE, flush=True)


def interrupted() -> None:
    """A server or operator hold also stops further Commons requests in this pass."""
    if SKIPPED.get() is False:
        incomplete()
        SKIPPED.set(True)


def picture_request(host: str, path: str) -> bool:
    host = host.lower().rstrip(".")
    return (host == HOST or host.endswith("." + HOST)
            or host in ("commons.m.wikimedia.org", "thumb.wikimedia.org")
            or (host == "upload.wikimedia.org" and path.startswith("/wikipedia/commons/")))


def _now() -> datetime:
    return datetime.now(UTC)


def _state(value: str, now: datetime) -> tuple[int, int]:
    """Escalate repeated refusals. A quiet day starts a fresh sequence."""
    if not value:
        return 0, 0
    try:
        record = json.loads(value)
        delay = int(record["seconds"])
        when = datetime.fromisoformat(record["at"])
        if delay not in DELAYS or when.tzinfo is None or when > now + timedelta(minutes=1):
            return 0, 0
        elapsed = (now - when).total_seconds()
        count = DELAYS.index(delay) + 1 if elapsed < 86400 else 0
        return max(0, min(delay, math.ceil(delay - elapsed))), count
    except (TypeError, ValueError, KeyError, OverflowError):
        return 0, 0


def _shared() -> tuple[bool, int, str]:
    """A short read per network call. Never open a database for writing to ask the question."""
    from . import db
    path = Path(db.DB_PATH)
    if not path.is_file():
        return False, 0, ""
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            data = dict(connection.execute("SELECT key, value FROM settings WHERE key IN (?,?)", (SWITCH, BUSY)))
        finally:
            connection.close()
    except sqlite3.Error as exc:
        log.warning("Could not check the Commons pause. Leaving requests for a later pass (%s).", exc)
        return False, 60, ""
    prior = data.get(BUSY, "")
    rest = _state(prior, _now())[0]
    return data.get(SWITCH) == "1", rest, prior if not rest else ""


def remaining() -> int:
    return _shared()[1]


def paused(database: Any = None) -> bool:
    if database is not None and hasattr(database, "get_setting"):
        return database.get_setting(SWITCH) == "1"
    return _shared()[0]


def switch(database: Any, pause: bool) -> None:
    """Resuming manually never removes a server hold."""
    database.set_setting(SWITCH, "1" if pause else "")


def attribute(conn: sqlite3.Connection, *, rate_limited: bool) -> None:
    """Only the worker that received this reply can be charged. Commit its outcome with the shared hold."""
    attempt = WORKER.get()
    if not attempt:
        return
    row = conn.execute("SELECT value FROM settings WHERE key=?", (WORKER_DAY,)).fetchone()
    try:
        day = json.loads(row[0]) if row else {}
        if not isinstance(day, dict) or day.get("attempt") != attempt:
            return
        if rate_limited:
            day["over"] = "Wikimedia asked for a pause today"
        elif day.get("refused") != attempt:
            day["refused"] = attempt
            count = day["refusals"] = int(day.get("refusals", 0)) + 1
            if count >= WORKER_LIMIT and not day.get("over"):
                day["over"] = f"Commons was too busy {count} times. No more background work today"
        else:
            return
    except (ValueError, TypeError, OverflowError):
        return
    conn.execute("UPDATE settings SET value=?, updated_at=? WHERE key=?",
                 (json.dumps(day), _now().isoformat(), WORKER_DAY))


def answered(previous: str) -> None:
    """An answer to an older request cannot cancel a newer refusal."""
    if not previous:
        return
    from .asset_pipeline import _hold_database

    try:
        with _hold_database()._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key=? AND value=?", (BUSY, previous))
    except (sqlite3.Error, OSError) as exc:
        log.warning("Could not reset the Commons backoff (%s).", exc)


def refused() -> int:
    """Record the first refusal in a window. Two late replies cannot count the same window twice."""
    from .asset_pipeline import _hold_database

    try:
        with _hold_database()._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = _now()
            attribute(conn, rate_limited=False)
            row = conn.execute("SELECT value FROM settings WHERE key=?", (BUSY,)).fetchone()
            rest, count = _state(row[0] if row else "", now)
            if rest:
                return rest
            seconds = DELAYS[min(count, len(DELAYS) - 1)]
            record = json.dumps({"at": now.isoformat(), "seconds": seconds})
            conn.execute("INSERT OR REPLACE INTO settings(key,value,updated_at) VALUES (?,?,?)",
                         (BUSY, record, now.isoformat()))
            return seconds
    except (sqlite3.Error, OSError) as exc:
        log.warning("Could not share the Commons pause. This worker will still stop (%s).", exc)
        return DELAYS[0]
