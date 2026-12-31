"""One Commons backoff for the renderer, photo fetcher and background worker."""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
BUSY = "commons-busy"
SWITCH = "commons-pictures-paused"
DELAYS = (10 * 60, 30 * 60, 2 * 3600)
WORKER_LIMIT = len(DELAYS)
PAUSED = "Picture searches are paused. Resume them under Work by itself. Your saved photos are still available."
HOST = "commons.wikimedia.org"


def picture_request(host: str, path: str) -> bool:
    return (host == HOST or host.endswith("." + HOST) or host == "commons.m.wikimedia.org"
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


def _shared() -> tuple[bool, int]:
    """A short read per network call. Never open a database for writing to ask the question."""
    from . import db
    path = Path(db.DB_PATH)
    if not path.is_file():
        return False, 0
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            data = dict(connection.execute("SELECT key, value FROM settings WHERE key IN (?,?)", (SWITCH, BUSY)))
        finally:
            connection.close()
    except sqlite3.Error as exc:
        log.warning("Could not check the Commons pause. Leaving requests for a later pass (%s).", exc)
        return False, 60
    return data.get(SWITCH) == "1", _state(data.get(BUSY, ""), _now())[0]


def remaining() -> int:
    return _shared()[1]


def paused(database: Any = None) -> bool:
    if database is not None and hasattr(database, "get_setting"):
        return database.get_setting(SWITCH) == "1"
    return _shared()[0]


def switch(database: Any, pause: bool) -> None:
    """Resuming manually never removes a server hold."""
    database.set_setting(SWITCH, "1" if pause else "")


def refused() -> int:
    """Record the first refusal in a window. Two late replies cannot count the same window twice."""
    from .asset_pipeline import _hold_database

    try:
        with _hold_database()._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = _now()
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
