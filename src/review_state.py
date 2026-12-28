"""
src/review_state.py
===================
Where each waiting review stands, in one answer for every screen: it can be approved; one step of yours comes first
(open it again, run its checks again, shorten the caption, look at a possible flash); or nothing of yours makes it
approvable and only a new version, or the later run of its topic, will do. The words and the way out are the review
card's own verdict (review_card.blocked), so no line sends you to a paid remake that the card itself does not ask for.

The first two are yours to decide and count as "need you"; the last stands on the pinned card in a line of its own.
`states` reads a review's files once for each version of them, its record, its run and its topic (`_seen`): the panel
asks every 20 seconds, under its lock."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

READY, OPEN, CHECKS, EDIT, FLASH, LOOK, NEW, AGAIN = (
    "ready", "open", "checks", "edit", "flash", "look", "new", "again")
# The way out in a few words, as a line of the pinned card or of Reviews says it
WORDS = {READY: "", OPEN: "open it again", CHECKS: "run its checks again", EDIT: "shorten the caption",
         FLASH: "look at a possible flash", LOOK: "a check stops it", NEW: "needs a new version",
         AGAIN: "its topic was made again"}
NOT_YOURS = (NEW, AGAIN)       # nothing you do on this one makes it approvable
STORED = "reviews-blocked"     # setting: the runs of NOT_YOURS as last looked at, for whoever asks every second
OUT = ("scheduled", "publishing", "published", "publish_unknown")


@dataclass(frozen=True)
class State:
    way: str = READY
    why: str = ""               # the card's reason, plain text

    @property
    def yours(self) -> bool:
        return self.way not in NOT_YOURS

    @property
    def words(self) -> str:
        return WORDS[self.way]


_seen: dict[tuple, State] = {}


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
        return found.st_mtime_ns, found.st_size
    except OSError:
        return None


def _key(db: Any, run_id: str, run: dict[str, Any], newer: str | None) -> tuple:
    """What the answer depends on; reading it opens no file of the run."""
    from . import publishable
    from .telegram_state import get
    record = get(db, publishable.REVIEW_COPY, run_id)
    later = (db.get_run(newer) or {}) if newer else {}
    topic = db.get_topic_by_id(run.get("topic_id") or "") or {}
    folder = Path(run["master_video_path"]).parent if run.get("master_video_path") else None
    return (str(getattr(db, "db_path", id(db))), run_id, json.dumps(record, sort_keys=True, default=str),
            run.get("updated_at"), publishable.copy_sources_digest(run.get("script_payload")), topic.get("updated_at"),
            publishable.current_release(), _stamp(folder / "release_report.json") if folder else None,
            newer, later.get("status"), bool(later.get("master_video_path")))


def state(db: Any, run_id: str) -> State:
    """Where this review stands. One that cannot be read now is taken as approvable: its card says what is wrong."""
    from .review_card import blocked
    from .review_evidence import ReviewEvidence
    try:
        run = db.get_run(run_id) or {}
        newer = db.made_again(run_id)
        key = _key(db, run_id, run, newer)
        if key not in _seen:
            evidence = ReviewEvidence.load(db, run_id, run)
            later = (db.get_run(newer) or {}) if newer else {}
            if evidence.again and not (later.get("master_video_path") or later.get("status") in OUT):
                evidence.again = ""     # still being made: this one is not overtaken before there is a video
            found = blocked(evidence, db.run_key(run_id))
            if len(_seen) > 256:
                _seen.clear()
            _seen[key] = State(found.way, found.short.removeprefix("Why: ")) if found else State()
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
