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
"""
import logging
import threading
import time
from typing import Any

from . import asset_pipeline
from .credits import PHOTO_RECORD_ERRORS, PoolBusy
from .db import CHECKING, PipelineDatabase

log = logging.getLogger(__name__)

RETRY_SECONDS = 15 * 60   # a check that could not be made (the set was busy, a source or the model failed) waits this
_retry_at: dict[str, float] = {}   # topic id -> monotonic time its check may be tried again (this process)
_checking = threading.Lock()       # one pass of check_waiting at a time in a process


def waiting(db: PipelineDatabase) -> list[dict[str, Any]]:
    """The topics that wait for their photo check, oldest first."""
    return [t for t in db.list_all_topics() if t.get("status") == CHECKING]


def check(db: PipelineDatabase, topic: dict[str, Any]) -> tuple[bool, str | None]:
    """Asks about one waiting topic's photos and settles it. (settled, reason): reason None when it joined the queue,
    else why it was parked. Not settled (it stays "checking" and is asked again after RETRY_SECONDS) when the check
    could not be made: a topic is parked on an answer, never on a failure to ask."""
    tid = topic["id"]
    try:
        # _ensure_pool, not ensure_pool: that one answers "not ready" for a set another writer holds (PoolBusy),
        # which here would park a topic on no answer
        asset_pipeline._ensure_pool(topic)   # the search and review a render would make; intake_ready judges it
        reason = None if asset_pipeline.intake_ready(tid) else asset_pipeline.intake_reason(tid)
    except PoolBusy:   # before PHOTO_RECORD_ERRORS: it is a ValueError, and a busy set is no answer
        _retry_at[tid] = time.monotonic() + RETRY_SECONDS
        log.info("Photo check for %s: its photos are being fetched or checked right now; asked again later.", tid)
        return False, None
    except PHOTO_RECORD_ERRORS as e:   # a damaged record is an answer: it cannot make a video as it is
        reason = f"its photo credits are unreadable ({e})"
    except Exception as e:  # noqa: BLE001 - a source, the model or the disk failed: no answer, so nothing is parked
        _retry_at[tid] = time.monotonic() + RETRY_SECONDS
        log.warning("Photo check for %s could not be made (%s); asked again later.", tid, e)
        return False, None
    _retry_at.pop(tid, None)
    settled = db.settle_photo_check(tid, reason)
    if settled:
        log.info("Photo check for %s: %s.", tid, f"parked, {reason}" if reason else "joined the queue")
    return settled, reason


def check_waiting(db: PipelineDatabase) -> list[tuple[dict[str, Any], str | None]]:
    """Checks every waiting topic, one at a time, until none is left to ask about now (topics that began to wait
    meanwhile included). [(topic, reason)] for those settled: reason None when it joined the queue. [] at once when
    a pass is already running in this process."""
    if not _checking.acquire(blocking=False):
        return []
    try:
        settled: list[tuple[dict[str, Any], str | None]] = []
        asked: set[str] = set()
        while True:
            topic = next((t for t in waiting(db) if t["id"] not in asked
                          and _retry_at.get(t["id"], 0.0) <= time.monotonic()), None)
            if topic is None:
                return settled
            asked.add(topic["id"])
            done, reason = check(db, topic)
            if done:
                settled.append((topic, reason))
    finally:
        _checking.release()


def admit_ready(db: PipelineDatabase, only: set[str] | None = None) -> list[str]:
    """Queues each waiting topic (of `only`, when given) whose photo set passes the readiness rule as it stands
    (asset_pipeline.intake_ready: a local read, no search). Each way into the queue calls it for its own topic
    (db.settle_ready), and a run's selection for all of them, so a topic with a ready set is never missed at a slot
    because the background check had not reached it yet. Nothing is parked."""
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
    made, ready (asset_pipeline.ensure_pool, the search a selection made for any queued topic before 2026-12-13) is
    queued and returned, so a slot never passes on a topic it would have made. Nothing is parked here: a topic this
    cannot make ready keeps waiting for the background check's own answer."""
    for topic in waiting(db):
        try:
            ready = asset_pipeline.ensure_pool(topic) and asset_pipeline.intake_ready(topic["id"])
        except PHOTO_RECORD_ERRORS:
            ready = False
        if ready and db.settle_photo_check(topic["id"], None):
            return topic
    return None


def not_ready(db: PipelineDatabase, assets_dir=None) -> dict[str, str]:
    """{topic id: reason} for the queued topics whose photo set does not pass the readiness rule as it stands (a
    local read, no search): what the operator's own `/queue check` parks. Topics queued before the intake check
    existed are never changed without that command."""
    reasons = {}
    for topic in db.list_all_topics():
        if topic.get("status") != "queued":
            continue
        try:
            if not asset_pipeline.intake_ready(topic["id"], assets_dir):
                reasons[topic["id"]] = asset_pipeline.intake_reason(topic["id"], assets_dir)
        except PHOTO_RECORD_ERRORS as e:
            reasons[topic["id"]] = f"its photo credits are unreadable ({e})"
    return reasons


def result_lines(settled: list[tuple[dict[str, Any], str | None]]) -> list[str]:
    """One plain line per settled topic for the operator's notice (not escaped)."""
    return [f"{t.get('title') or t['id']}: " + (f"needs photos ({reason})" if reason else "joined the queue")
            for t, reason in settled]
