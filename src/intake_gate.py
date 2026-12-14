"""
src/intake_gate.py
==================
The intake photo check (operator ruling 2026-12-13): "for every topic added, before it is added, check with the
existing sources whether it has a sufficient, appropriate photo set for rendering. If not, it is not added to the
queue." The audit of that day found no photo check on any way into the queue: 19 of 19 queued topics on development
failed the render's readiness rule, and 8 of them had no search terms at all.

Every way into the queue writes db.entry_status(): the topic waits as "checking", outside the queue. Here it is asked
about with the routine a render uses (asset_pipeline.ensure_pool, its fetch-period and "a human decision stands" rules
included; no second readiness rule) and settled: queued, or parked as "needs_photos" with the reason
asset_pipeline.not_ready_reason gives. A parked topic is never discarded: Queue lists it with its reason, and it is
checked again when the operator asks or adds photos.

The search and the vision review take minutes (median 122 s, longest 385 s over 72 cycles in the development log), so
check_waiting runs in the daemon's own background job (main.py), never in a Telegram handler and never under the run
lock. A run's worker asks only when its own selection would otherwise start nothing (admit_ready, admit_first_passing).

It never searches or has a model look at a photo beside a run that is producing (re-review of 2026-12-13, R3): the
job hands in `run_active`, the check waits while it says yes (the step in hand is finished first) and goes on when
the run is over. The run lock is only looked at, never held.
"""
import logging
import threading
from datetime import UTC, datetime
from typing import Any

from . import asset_pipeline
from .credits import PHOTO_RECORD_ERRORS, PoolBusy
from .db import CHECKING, PipelineDatabase

log = logging.getLogger(__name__)

_checking = threading.Lock()       # one pass of check_waiting at a time in a process: one topic, one search at a time
COULD_NOT = "could not check photos yet: "


class _RunActive(Exception):
    """A run began producing while a topic was being checked: the check stops where it is and nothing is recorded."""


def _idle() -> bool:
    return False


def waiting(db: PipelineDatabase) -> list[dict[str, Any]]:
    """The topics that wait for their photo check, oldest first."""
    return [t for t in db.list_all_topics() if t.get("status") == CHECKING]


def _answer(topic: dict[str, Any], search, run_active=_idle) -> tuple[bool, str, list[str]]:
    """(ready, reason, unasked): makes the set ready with `search` (the render's own routine), has the picture
    screen look at usable photos it never saw, and reads the one rule (asset_pipeline.intake_state). `unasked` says
    what could not be asked: a failed or timed-out search, a review or a screen that did not run. With anything in
    it and the set not ready there is no answer yet (review of 2026-12-13, B1: a failed search parked a topic as
    "the fetch found nothing new"). Raises _RunActive when `run_active` says a run is producing, before the search
    and before or between the screen's looks: no answer, and no failed try either."""
    tid = topic["id"]
    with asset_pipeline.noting_unasked() as unasked:
        if run_active():
            raise _RunActive
        search(topic)
        state = asset_pipeline.intake_state(tid)
        if not state["ready"] and state["unscreened"]:
            if run_active():
                raise _RunActive
            asset_pipeline.screen_for_intake(topic, state["unscreened"], run_active=run_active)
            state = asset_pipeline.intake_state(tid)
            if not state["ready"] and state["unscreened"] and run_active():
                raise _RunActive
            if not state["ready"] and state["unscreened"]:
                unasked.append(f"{len(state['unscreened'])} photos could not be screened for burned-in text yet")
        if not state["ready"] and state["unchecked"]:
            unasked.append(f"{state['unchecked']} photos could not be looked at yet")
    return bool(state["ready"]), str(state["reason"]), list(unasked)


def check(db: PipelineDatabase, topic: dict[str, Any], run_active=_idle) -> tuple[bool, str | None]:
    """Asks about one waiting topic's photos and settles it. (settled, reason): reason None when it joined the queue,
    else why it was parked. A topic is parked on a completed answer only. When the check could not be made (the set
    was busy, a search failed or timed out, the review or the screen was unavailable, anything raised) it is not
    settled: it stays "checking", the Queue card says "could not check photos yet: <what>", and it is asked again
    after db.PHOTO_CHECK_BACKOFF (15 minutes, 1 hour, 6 hours, then daily). When a run is producing (`run_active`)
    it is not asked, or is left where the check stood, with no failed try counted: the next pass goes on."""
    tid = topic["id"]
    try:
        # _ensure_pool, not ensure_pool: that one answers "not ready" for a set another writer holds (PoolBusy)
        ready, reason, unasked = _answer(topic, asset_pipeline._ensure_pool, run_active)
    except _RunActive:
        log.info("Photo check for %s waits: a run is producing.", tid)
        return False, None
    except PoolBusy:   # before PHOTO_RECORD_ERRORS: it is a ValueError, and a busy set is no answer
        ready, reason, unasked = False, "", ["its photos are being fetched or checked right now"]
    except PHOTO_RECORD_ERRORS as e:   # a damaged record is an answer: it cannot make a video as it is
        ready, reason, unasked = False, f"its photo credits are unreadable ({e})", []
    except Exception as e:  # noqa: BLE001 - a source, the model or the disk failed: no answer, so nothing is parked
        log.warning("Photo check for %s could not be made (%s).", tid, e)
        ready, reason, unasked = False, "", [f"the check stopped with an error ({type(e).__name__})"]
    if not ready and unasked:
        due = db.defer_photo_check(tid, COULD_NOT + "; ".join(unasked))
        log.info("Photo check for %s could not be made (%s); asked again after %s.", tid, "; ".join(unasked), due)
        return False, None
    settled = db.settle_photo_check(tid, None if ready else reason)
    if settled:
        log.info("Photo check for %s: %s.", tid, "joined the queue" if ready else f"parked, {reason}")
    return settled, None if ready else reason


def due(db: PipelineDatabase) -> list[dict[str, Any]]:
    """The waiting topics whose check may be made now: never asked, or past the time a failed try set."""
    waits, now = db.photo_check_waits(), datetime.now(UTC).isoformat()
    return [t for t in waiting(db) if str((waits.get(t["id"]) or {}).get("next") or "") <= now]


def check_waiting(db: PipelineDatabase, run_active=_idle) -> list[tuple[dict[str, Any], str | None]]:
    """Checks every waiting topic that is due, one at a time (a burst of adds is never N searches at once), until
    none is left to ask about now (topics that began to wait meanwhile included) or a run is producing
    (`run_active`: the pass ends, and the next one goes on from the topic it stopped at). [(topic, reason)] for
    those settled: reason None when it joined the queue. [] at once when a pass is already running in this
    process."""
    if not _checking.acquire(blocking=False):
        return []
    try:
        settled: list[tuple[dict[str, Any], str | None]] = []
        asked: set[str] = set()
        while True:
            topic = None if run_active() else next((t for t in due(db) if t["id"] not in asked), None)
            if topic is None:
                return settled
            asked.add(topic["id"])
            done, reason = check(db, topic, run_active)
            if done:
                settled.append((topic, reason))
    finally:
        _checking.release()


def admit_ready(db: PipelineDatabase, only: set[str] | None = None) -> list[str]:
    """Queues each waiting topic (of `only`, when given) whose photo set passes the intake rule as it stands
    (asset_pipeline.intake_ready: a local read, no search, no model, nothing written). Each intake path calls it for
    its own topic (db.settle_ready), and a run's selection for all of them, so a topic with a ready, screened set is
    never missed at a slot because the background check had not reached it yet. Nothing is parked."""
    admitted = []
    for topic in waiting(db):
        if only is not None and topic["id"] not in only:
            continue
        try:
            ready = asset_pipeline.intake_ready(topic["id"])
        except PHOTO_RECORD_ERRORS:
            ready = False
        if ready and db.settle_photo_check(topic["id"], None):
            admitted.append(topic["id"])
    return admitted


def admit_first_passing(db: PipelineDatabase) -> dict[str, Any] | None:
    """For a run whose selection found nothing to make: the first waiting topic whose photo set is, or can now be
    made, ready (asset_pipeline.ensure_pool, the search a selection made for any queued topic before 2026-12-13,
    then the screen the render itself would run next) is queued and returned, so a slot never passes on a topic it
    would have made. Nothing is parked or deferred here: a topic this cannot make ready keeps waiting for the
    background check's own answer."""
    for topic in waiting(db):
        try:
            ready, _, _ = _answer(topic, asset_pipeline.ensure_pool)
        except PHOTO_RECORD_ERRORS:
            ready = False
        if ready and db.settle_photo_check(topic["id"], None):
            return topic
    return None


def not_ready(db: PipelineDatabase, assets_dir=None) -> tuple[dict[str, str], list[str]]:
    """What the operator's own `/queue check` moves out of the queue, by the intake rule as each set stands (a local
    read: no search, no model): ({topic id: reason} for the queued topics whose set is not ready: parked; [topic
    id] for those short because photos were never screened or never looked at by the review: no answer yet
    (re-review of 2026-12-13, R4: "N not yet checked" parked a set nobody had asked about), so they wait under
    Checking photos and the background check reviews and screens them as it does an intake). Topics queued before
    the intake check existed are never changed without that command."""
    reasons, to_screen = {}, []
    for topic in db.list_all_topics():
        if topic.get("status") != "queued":
            continue
        try:
            state = asset_pipeline.intake_state(topic["id"], assets_dir)
        except PHOTO_RECORD_ERRORS as e:
            reasons[topic["id"]] = f"its photo credits are unreadable ({e})"
            continue
        if state["ready"]:
            continue
        if state["unscreened"] or state["unchecked"]:
            to_screen.append(topic["id"])
        else:
            reasons[topic["id"]] = state["reason"]
    return reasons, to_screen


def result_lines(settled: list[tuple[dict[str, Any], str | None]]) -> list[str]:
    """One plain line per settled topic for the operator's notice (not escaped)."""
    return [f"{t.get('title') or t['id']}: " + (f"needs photos ({reason})" if reason else "joined the queue")
            for t, reason in settled]
