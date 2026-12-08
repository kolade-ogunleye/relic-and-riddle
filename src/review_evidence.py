"""The release checks and posting copy that authorize a Telegram review decision."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import publishable
from .checkpoints import fingerprint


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


@dataclass
class ReviewEvidence:
    report: dict | None
    posted: dict
    blockers: list[dict]

    @classmethod
    def _assess(cls, db, run, report, posted):
        from .release import blocking_checks
        posted = publishable.checked_review_copy(db, run, posted)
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
                posted = {"error": "The saved posting copy could not be verified. Resend this review."}
        report = read_gate(run.get("master_video_path"))
        # The report may have been replaced after the delivery, or its recheck may have failed while an old
        # passing file remained. An older card without this binding can obtain it by resending for review.
        if report and gate_digest != fingerprint(report):
            report = None
        return cls._assess(db, run, report, posted)

    @property
    def hold(self):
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
        three named, the rest counted ("Video check, Source files, Story credits and 2 more"); "" when none blocks.
        The hold line and the review's lede (rc-blockline) both name them with this."""
        from .release import plain_check
        names = list(dict.fromkeys(plain_check(c.get("name")) for c in self.blockers))
        return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
