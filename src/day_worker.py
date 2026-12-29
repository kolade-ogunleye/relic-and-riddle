"""The waiting topics brought on by day (rc98): one step every ten minutes while nothing else goes on, with the night's
own functions and rules (src/topic_intake.py):

  look     the pictures a waiting topic has and no one has judged
  search   pictures for the next waiting topic; while Commons' search rests, by listing its categories
  sheet    the facts of a topic whose pictures are ready

Each step is one topic. What the day has had is written before a step begins, so a restart repeats nothing and gives no
second share. Nothing begins without `held` being empty: the switch, Pause, a run, a version to install, other nightly
work, Wikimedia's hold, the disk, and three limits a day (config.DAY_WORKER_*). A search ends within seconds once a run
or a version waits. It makes topics ready; it starts no run and approves only what the night's review would."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from . import autopilot, config, recovery

log = logging.getLogger(__name__)

JOB = "the day worker"   # its lease: the release deployer waits for the step (scripts/release_gate.py)
DAY = "day-worker"       # {"day", "searches", "sheets", "usd", "looked": [ids], "searched": {id: n}, "sheeted": [ids],
#                          "missed": 1 once such a topic was searched, "last", "over"}
MARGIN = timedelta(minutes=30)   # kept free before the daily run and the nightly pass
ROOM_USD = 0.5   # left under the day's limit for everything
TIMES = 2        # a topic whose search was cut short is asked for once more the same day


def today(db: Any, now: datetime) -> dict[str, Any]:
    kept, name = recovery._load(db, DAY), autopilot._midnight(now).date().isoformat()
    if kept.get("day") == name:
        return kept
    return {"day": name, "searches": 0, "sheets": 0, "usd": 0.0, "looked": [], "searched": {}, "sheeted": []}


def _keep(db: Any, now: datetime, **fields: Any) -> dict[str, Any]:
    new = {**today(db, now), **fields}
    db.set_setting(DAY, json.dumps(new))
    return new


def fits(seconds: float, now: datetime | None = None) -> bool:
    """Whether work of so many seconds, begun now, ends well before the daily run and the nightly pass."""
    from .asset_pipeline import NIGHTLY_HOUR
    from .idea_pool import before_the_night, before_the_run
    from .local_time import local
    now, more = now or datetime.now(UTC), seconds + MARGIN.total_seconds()
    at = local(now)
    if at.hour == NIGHTLY_HOUR and at.minute < 15:   # the night begins now, and its lease stands from then on
        return False
    return before_the_run(more, now) and (NIGHTLY_HOUR <= at.hour < 12 or before_the_night(more, now))


def _other_work(db: Any, now: datetime) -> bool:
    """Whether another job of the daemon goes on (the night, the evening's ideas, the improvement cycle, updates)."""
    with db._conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'busy:%' AND value <> ''").fetchall()
    for key, value in rows:
        try:
            lease = json.loads(value)
            fresh = now - datetime.fromisoformat(lease["started"]) < timedelta(hours=6)
        except (ValueError, KeyError, TypeError):
            continue
        if fresh and key != "busy:" + JOB and not lease.get("review"):
            return True
    return False


def held(db: Any, now: datetime | None = None) -> str:
    """Why no step is made now, "" when one may be."""
    from . import asset_pipeline as ap
    from . import cadence, topic_intake
    from .control import is_paused
    from .idea_pool import _goes_first
    now = now or datetime.now(UTC)
    if not autopilot.active(db):
        return "it is switched off"
    if is_paused(db):
        return "everything is paused"
    if why := _goes_first(db, False):
        return why
    if _other_work(db, now):
        return "other work goes on"
    day = today(db, now)
    if day.get("over"):
        return day["over"]
    if until := ap.rate_limit_hold():
        from .local_time import until_words
        return f"Wikimedia asked for a pause until {until_words(until)}"
    if ap.documentary_space_short():
        return "the disk is nearly full"
    if day["usd"] >= config.DAY_WORKER_USD:
        return f"its ${config.DAY_WORKER_USD:.2f} for today are used"
    if why := autopilot.money(db, now, lambda: False, ROOM_USD):   # it needs no voice
        return why
    if cadence.ready_topics(db)[0] >= topic_intake.FILL_UNTIL and _to_judge(db, day) is None:
        return f"{topic_intake.FILL_UNTIL} topics are ready"
    return ""


Sheet = Callable[[Callable[[float], bool], Sequence[str], Callable[[str], None]], int]


def step(db: Any, sheet: Sheet, now: datetime | None = None) -> str:
    """One step, the first there is; what it did in a few words, "" for nothing. `sheet(fits, but, begins)`: builds the
    facts of one waiting topic whose pictures are ready, none of `but`, calls `begins` with it first, and says how many
    it looked up."""
    now = now or datetime.now(UTC)
    if why := held(db, now):
        log.debug("The day worker waits: %s.", why)
        return ""
    began = datetime.now(UTC).isoformat()
    did = _look(db, now) or _search(db, now) or _sheet(db, now, sheet)
    if did:
        day = today(db, now)
        _keep(db, now, usd=round(day["usd"] + db.spend_since(began), 4), last=did, at=now.isoformat())
        log.info("The day worker: %s.", did)
    return did


def _to_judge(db: Any, day: dict[str, Any]) -> dict[str, Any] | None:
    """The next topic with pictures to look at, those the queue takes first before the others: rc104 asks of a ready set
    too whether each picture counts (src/fitting.py), before a run takes it."""
    from . import topic_intake
    from .db import QueueEmpty
    try:
        rows = [t for t in db.ranked_topics() if t["status"] == "queued" and t["id"] not in day["looked"]]
    except QueueEmpty:
        return None
    ready = [t for t in rows if topic_intake.pictures(t["id"]).pictures_ready]
    for some in (ready, [t for t in rows if t not in ready]):
        judged, unchecked = topic_intake.to_look_at(some)
        if topic := next(iter([*judged, *unchecked]), None):
            return topic
    return None


def _waiting(db: Any) -> list[dict[str, Any]]:
    from . import topic_intake
    from .db import QueueEmpty
    try:
        return [t for t in db.ranked_topics() if t["status"] == "queued" and not topic_intake.pictures(
            t["id"]).pictures_ready]
    except QueueEmpty:
        return []


def _name(topic: dict[str, Any]) -> str:
    return str(topic.get("title") or topic["id"])


def _look(db: Any, now: datetime) -> str:
    from . import asset_pipeline as ap
    from .image_review import review_pool
    if not fits(ap.TARGET_POOL * ap.REVIEW_SECONDS_PER_PHOTO, now):
        return ""
    day = today(db, now)
    topic = _to_judge(db, day)
    if topic is None:
        return ""
    _keep(db, now, looked=[*day["looked"], topic["id"]])
    try:
        status = review_pool(topic, ap.ASSETS_DIR / topic["id"], again=True)["status"]
    except Exception as e:  # noqa: BLE001 - one set's failure never ends the day
        log.warning("Waiting topic %s: its review failed: %s", topic["id"], e)
        status = "its review failed"
    return f"looked at the pictures of {_name(topic)}: {status}"


def _to_search(db: Any, now: datetime, day: dict[str, Any]) -> dict[str, Any] | None:
    """The next waiting topic pictures are looked for, in the night's order."""
    from . import asset_pipeline as ap
    from . import topic_intake
    rests = ap.search_rests()

    def may(topic: dict[str, Any]) -> bool:
        return not rests or ap.listing_due(topic, topic_intake._record(topic["id"], None), now)
    for topic in topic_intake.due_for_search(_waiting(db), None, now):
        if day.get("missed") and topic_intake.pictures(topic["id"]).kind == topic_intake.MISSED:
            continue   # one a day of those without the picture their question asks for, as in a night
        if day["searched"].get(topic["id"], 0) < TIMES and may(topic):
            return topic
    return None


def _ends(db: Any) -> bool:
    """Whether a search ends now: the switch, Pause, a run or a version (review: the first two were not asked)."""
    from .control import is_paused
    from .idea_pool import _goes_first
    return not autopilot.active(db) or is_paused(db) or bool(_goes_first(db, False))


def _search(db: Any, now: datetime) -> str:
    from . import asset_pipeline as ap
    from . import topic_intake
    day = today(db, now)
    seconds = config.PHOTO_POOL_FETCH_PASSES * (ap.FETCH_TIMEOUT + ap.TARGET_POOL * ap.REVIEW_SECONDS_PER_PHOTO)
    if day["searches"] >= config.DAY_WORKER_SEARCHES or not fits(seconds, now):
        return ""
    topic = _to_search(db, now, day)
    if topic is None:
        return ""
    tid = topic["id"]
    if topic_intake.pictures(tid).kind == topic_intake.MISSED:
        _keep(db, now, missed=1)
    _keep(db, now, searches=day["searches"] + 1, searched={**day["searched"], tid: day["searched"].get(tid, 0) + 1})
    try:
        with ap.stop_when(lambda: _ends(db)):
            ready = ap.ensure_pool(topic, refresh=True)
        found = topic_intake.pictures(tid).why or ("its pictures are ready" if ready else "still short")
    except ap.SearchStopped:
        found = "ended for something that goes first"
    except Exception as e:  # noqa: BLE001 - one topic's failure never ends the day
        log.warning("Waiting topic %s: the search for its pictures failed: %s", tid, e)
        found = "the search failed"
    if ap.search_rests():   # cut short by a busy Commons: no search of the day's share (TIMES still holds)
        _keep(db, now, searches=day["searches"])
    if ap.rate_limit_hold():   # a 429: no more searches today, whenever the hold ends
        _keep(db, now, over="Wikimedia asked for a pause today")
    return f"looked for pictures of {_name(topic)}: {found}"


def _sheet(db: Any, now: datetime, sheet: Sheet) -> str:
    from .topic_intake import SHEET_SECONDS
    day = today(db, now)
    if day["sheets"] >= config.DAY_WORKER_SHEETS or not fits(SHEET_SECONDS, now):
        return ""
    names: list[str] = []

    def begins(topic_id: str) -> None:   # one try a day each: a topic that gives no facts never takes the others' share
        names.append(_name(db.get_topic_by_id(topic_id) or {"id": topic_id}))
        kept = today(db, now)
        _keep(db, now, sheets=kept["sheets"] + 1, sheeted=[*kept.get("sheeted", []), topic_id])
    sheet(lambda seconds: fits(seconds, now), day.get("sheeted", []), begins)
    return f"looked up the facts of {names[0]}" if names else ""


def line(db: Any, now: datetime | None = None) -> str:
    """What the day has had, for the page of Work by itself."""
    now = now or datetime.now(UTC)
    day, why = today(db, now), held(db, now)
    said = (f"Between the runs it looks for pictures and facts: {day['searches']} of {config.DAY_WORKER_SEARCHES} "
            f"searches and {day['sheets']} of {config.DAY_WORKER_SHEETS} fact sheets today (${day['usd']:.2f} of "
            f"${config.DAY_WORKER_USD:.2f}).")
    return said + (f" Now it waits: {why}." if why else "")
