"""The release checks and posting copy that authorize a Telegram review decision."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import publishable
from .checkpoints import fingerprint
from .story_retired import without_checks


def valid_gate(report):
    """A complete set of named check results, or None when the verdict cannot be read."""
    checks = report.get("checks") if isinstance(report, dict) else None
    if not isinstance(checks, list) or not checks or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip()
            and c.get("status") in ("pass", "fail", "needs_review") for c in checks):
        return None
    statuses = {c["status"] for c in checks}
    verdict = "fail" if "fail" in statuses else "needs_review" if "needs_review" in statuses else "pass"
    if report.get("status", verdict) != verdict or type(report.get("dry_run", False)) is not bool:
        return None
    return report


def read_gate(master):
    if master:
        try:
            return valid_gate(json.loads((Path(master).parent / "release_report.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return None


MADE_BEFORE_HOLD = "Made before this release · open it again to post it"
MADE_BEFORE_NOTE = "made before this release: open it again to post it"   # Status, Reviews, the panel item


OUTDATED = "Its facts are outdated: its topic was given new ones since"


@dataclass
class ReviewEvidence:
    report: dict | None
    posted: dict
    blockers: list[dict]
    again: str = ""   # another run of its topic that waits, is booked or went out since (db.made_again): its name
    making: bool = False   # that one is still being made: if it ends without a video, this one is next
    outdated: bool = False   # rc103: its topic was given other facts since (topic_updates.other_record)
    later: str = ""   # why the later one waits and cannot be approved either (review_state's words)

    @classmethod
    def _assess(cls, db, run, report, posted):
        from .release import blocking_checks
        posted = publishable.checked_review_copy(db, run, posted)
        report = without_checks(report)
        if report:
            # A dry report can contain checks that still hold a live post. Use the actual posting plan.
            report = {**report, "dry_run": posted.get("posting") == "dry_run"}
        return cls(report, posted, blocking_checks(report, dry_run=bool(report and report["dry_run"])))

    @classmethod
    def assess(cls, db, run, report, posted):
        """A sender's earlier recheck must still match the evidence on disk when the keyboard is built."""
        current = read_gate(run.get("master_video_path"))
        return cls._assess(db, run, current if current == report else None, posted)

    @classmethod
    def load(cls, db, run_id, run=None):
        if run is None:
            run = db.get_run(run_id) or {}
        try:
            posted = publishable.load_record(db, run_id)
        except (ValueError, sqlite3.Error):
            posted = {"error": "The saved posting copy could not be read."}
        gate_digest = None
        if isinstance(posted, dict):
            gate_digest = posted.pop("release_digest", None)
            copy_digest = posted.pop("copy_digest", None)
            if not posted.get("error") and copy_digest != fingerprint(posted):
                posted = {"error": "The saved posting copy could not be verified. Open this review again."}
        report = read_gate(run.get("master_video_path"))
        # The report may have been replaced after the delivery, or its recheck may have failed while an old
        # passing file remained. An older card without this binding can obtain it by resending for review.
        if report and gate_digest != fingerprint(report):
            report = None
        found = cls._assess(db, run, report, posted)
        found.posted = publishable.as_planned(db, run_id, found.posted)
        newer = db.made_again(run_id) if hasattr(db, "made_again") else None
        done = db.made_again(run_id, video=True) if newer else None
        found.again, found.making = db.run_label(done or newer) if newer else "", bool(newer and not done)
        from . import topic_updates
        found.outdated = hasattr(db, "get_setting") and topic_updates.other_record(db, run_id)
        if done and (db.get_run(done) or {}).get("status") == "pending_approval":
            from .review_state import state
            found.later = state(db, done).words
        return found

    @property
    def hold(self):
        if self.making:
            return "Its topic is being made again now"
        if self.again:
            return f"Its topic was made again since: {self.again}"
        if self.outdated:
            return OUTDATED
        if self.posted.get(publishable.MADE_BEFORE_RELEASE):
            # r5: a card an earlier release wrote, not an edit (publishable.made_before_release): Resend for review
            # makes it again with the text this release posts. It still never posts as it is.
            return MADE_BEFORE_HOLD
        if self.posted.get("error"):
            return "Posting held · post text needs attention"
        if self.report is None:
            return "Release checks unavailable for this version"
        if self.blockers:
            shown = self.blocker_names
            return (f"A check blocks this version: {shown}" if len(self.blockers) == 1
                    else f"{len(self.blockers)} checks block this version: {shown}")
        return ""

    @property
    def blocker_names(self) -> str:
        """D-12: the checks that block this version, in plain words (release.PLAIN_CHECKS), never their keys: at most
        three named, the rest counted ("Video check, Source files, Photo credits and 2 more"); "" when none blocks.
        The hold line and the review's lede (rc-blockline) both name them with this."""
        from .release import plain_check
        names = list(dict.fromkeys(plain_check(c.get("name")) for c in self.blockers))
        return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


_MADE_BEFORE: dict[tuple, bool] = {}


def made_before_release(db, run_id: str) -> bool:
    """Whether the run's review card is held only because an earlier release wrote its post text (the hold
    MADE_BEFORE_HOLD): Status, Reviews and the notifications panel's review item say so, as the card does. Read as
    the card reads it (ReviewEvidence.load), once for a given card, payload and release (the panel's conditions ask
    every few seconds); False when it cannot be read."""
    try:
        from .telegram_state import get
        record = get(db, publishable.REVIEW_COPY, run_id)
        if not isinstance(record, dict):
            return False
        run = db.get_run(run_id) or {}
        key = (str(getattr(db, "db_path", id(db))), run_id, record.get("copy_digest"),
               publishable.copy_sources_digest(run.get("script_payload")), publishable.current_release())
        if key not in _MADE_BEFORE:
            if len(_MADE_BEFORE) > 256:
                _MADE_BEFORE.clear()
            _MADE_BEFORE[key] = bool(ReviewEvidence.load(db, run_id, run).posted.get(publishable.MADE_BEFORE_RELEASE))
        return _MADE_BEFORE[key]
    except Exception:  # noqa: BLE001 - a line of a screen: never a crash, never a guess
        return False
