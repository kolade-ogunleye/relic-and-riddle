"""
src/review_state.py
===================
Where each waiting review stands, in one answer for every screen: it can be approved; one step of yours comes first
(open it again, run its checks again, edit its text, look at a possible flash); or nothing of yours makes it
approvable and only a new version, or the later run of its topic, will do. The words and the way out are the review
card's own verdict (review_card.blocked), so no line sends you to a paid remake that the card itself does not ask for.

The first two are yours to decide and count as "need you"; the last stands on the pinned card in a line of its own.
`states` reads a review's files once for each version of them, its record, its run and its topic (`_seen`): the panel
asks every 20 seconds, under its lock."""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

READY, OPEN, CHECKS, EDIT, TEXT, FLASH, NEW, AGAIN, MAKING = (
    "ready", "open", "checks", "edit", "text", "flash", "new", "again", "making")
# The way out in a few words, as a line of the pinned card or of Reviews says it
WORDS = {READY: "", OPEN: "open it again", CHECKS: "run its checks again", EDIT: "shorten the caption",
         TEXT: "edit its text", FLASH: "look at a possible flash", NEW: "needs a new version",
         AGAIN: "its topic was made again", MAKING: "its topic is being made again now"}
# ... and in a push, whose one line holds 40 characters with the name
RING = {**WORDS, CHECKS: "run its checks", EDIT: "shorten caption", FLASH: "possible flash"}
NOT_YOURS = (NEW, AGAIN, MAKING)   # nothing you do on this one makes it approvable
STORED = "reviews-blocked"     # setting: the runs of NOT_YOURS as last looked at, for whoever asks every second


@dataclass(frozen=True)
class State:
    way: str = READY
    why: str = ""               # the card's reason, plain text
    do: str = ""                # what the card says to do about it, plain text

    @property
    def yours(self) -> bool:
        return self.way not in NOT_YOURS

    @property
    def words(self) -> str:
        return WORDS[self.way]


RECORDING = "review-recording:"     # setting, by run: when its first delivery began to put its files on record
RECORDS_WITHIN = 600.0              # seconds: about 25 on production; one that takes longer was cut off by a crash


def recording(db: Any, run_id: str, now: float | None = None) -> bool:
    """Whether this review is only now being put on record (telegram_bot.send_approval_request): its approval is
    stored first, its files and posting copy some 25 seconds later, and until then it reads as one to open again.
    False once it is on record, and once RECORDS_WITHIN is over: a crash left it unbound, and it says so."""
    from .publishable import shown_record
    try:
        began = float(db.get_setting(RECORDING + run_id) or 0)
        now = time.time() if now is None else now
        return 0 <= now - began < RECORDS_WITHIN and not shown_record(db, run_id)
    except (AttributeError, TypeError, ValueError, sqlite3.Error):
        return False


@contextmanager
def being_recorded(db: Any, run_id: str) -> Iterator[None]:
    """Marks the delivery of a review for `recording`. The mark goes when the delivery ends, however it ends; a mark
    that cannot be written costs at most a wrong word in a notice, never the review."""
    def mark(value: str) -> None:
        try:
            db.set_setting(RECORDING + run_id, value)
        except (AttributeError, sqlite3.Error) as e:
            log.debug("The recording of the review of %s could not be marked: %s", run_id, e)
    mark(str(time.time()))
    try:
        yield
    finally:
        mark("")


_seen: dict[tuple, State] = {}


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
        return found.st_mtime_ns, found.st_size
    except OSError:
        return None


def _key(db: Any, run_id: str, run: dict[str, Any]) -> tuple:
    """What the answer depends on; reading it opens no file of the run."""
    from . import publishable
    from .telegram_state import get
    from .topic_updates import other_record
    record = get(db, publishable.REVIEW_COPY, run_id)
    topic = db.get_topic_by_id(run.get("topic_id") or "") or {}
    folder = Path(run["master_video_path"]).parent if run.get("master_video_path") else None
    return (str(getattr(db, "db_path", id(db))), run_id, json.dumps(record, sort_keys=True, default=str),
            run.get("updated_at"), publishable.copy_sources_digest(run.get("script_payload")), topic.get("updated_at"),
            publishable.current_release(), _stamp(folder / "release_report.json") if folder else None,
            other_record(db, run_id), db.made_again(run_id), later := db.made_again(run_id, video=True),
            state(db, later).way if later and (db.get_run(later) or {}).get("status") == "pending_approval" else "")


def state(db: Any, run_id: str) -> State:
    """Where this review stands. One that cannot be read now is taken as approvable: its card says what is wrong."""
    from .review_card import blocked
    from .review_evidence import ReviewEvidence
    try:
        run = db.get_run(run_id) or {}
        key = _key(db, run_id, run)
        if key not in _seen:
            evidence = ReviewEvidence.load(db, run_id, run)
            found = blocked(evidence, db.run_key(run_id))
            if len(_seen) > 256:
                _seen.clear()
            _seen[key] = State(
                found.way, found.short.removeprefix("Why: "),
                found.more[-1].removeprefix("What fixes it: ")) if found else State()
        return _seen[key]
    except Exception as e:  # noqa: BLE001 - a line of a screen: never a crash, never a guess against the review
        log.warning("Where the review of %s stands could not be read: %s", run_id, e)
        return State()


def states(db: Any) -> dict[str, State]:
    """{run: where it stands} of every waiting review, the newest first; what `stored` tells is kept with it."""
    found = {run_id: state(db, run_id) for run_id, _ in db.waiting_reviews()}
    kept = json.dumps(sorted(run for run, s in found.items() if not s.yours))
    if (db.get_setting(STORED) or "[]") != kept:
        db.set_setting(STORED, kept)
    return found


def yours(db: Any) -> list[str]:
    """The waiting reviews that are yours to decide on, the newest first: the one count of every screen."""
    return [run for run, s in states(db).items() if s.yours]


def stored(db: Any) -> int:
    """How many `yours` are, by the last look at the others: nothing is read of a review, so it can be asked often."""
    try:
        others = set(json.loads(db.get_setting(STORED) or "[]"))
    except (AttributeError, TypeError, ValueError):
        others = set()
    waiting = int(db.count_reviews_waiting())
    return waiting - sum(run in others for run, _ in db.waiting_reviews()) if others and waiting else waiting
