"""Story images are retired (owner ruling, 2026-12-24): none is written, drawn, reviewed, booked or posted any more.

What is left here is only for episodes an earlier release made. Their review and their fact check are signed over what
they held then, the two Story pictures and the Story lines of the script included, so both are still read where a
signature is checked (telegram_state.review_fingerprint, `signed_pairs`): nothing approved or booked is refused, or
made again, for a picture that is no longer posted. Their Story bookings are cancelled once (`cancel_bookings`), and a
Story picture edit that rc90 left half way is finished (`settle_edits`). Past Story posts keep their history: their
bookings, receipts and audience rows are not touched.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

KIND = "story"                  # an earlier release's booking and content ledger kind; its receipts' channel ends in it
REASON = "Stories are no longer posted"                 # on the booking, and read as it is by an earlier release
OPEN = ("pending", "waiting", "blocked")
CHECKS = ("story_credits", "story_frames")               # the release checks of the Story pictures
# The checks that judge the whole episode: their rows about a Story picture hold nothing, every other row stands
SHARED_CHECKS = ("visual_checks", "drawn_figures", "signed_figures_agree")
_SETTLED = "Its findings were all about the Story pictures, which are no longer posted."
_STORY_FAULT = re.compile(r"^stories/story_[\w-]+\.(?:jpe?g|png)\b")   # figure_gate names the picture first
_STORY_VALUE = re.compile(r"\(story_slides\[\d+\]")                  # one side of a disagreement is a Story line
UNANSWERED = "the upload was interrupted before its answer came"

# A line of the Story block rc90's Edit text sent ("story 1 line 1: ..."): in a caption sent back from such a message
# it is no caption text
EDIT_LINE = re.compile(r"^[ \t]*story[ \t]*[1-9][ \t]*(?:small[ \t]+heading|line[ \t]*[12]|sentence)[ \t]*:",
                       re.IGNORECASE | re.MULTILINE)
EDIT_REFUSED = ("❌ Not changed: this text has lines for the Story pictures (“story 1 line 1: …”), which are no longer "
                "made. Take them out and send it again.")
_STAGED, _BEFORE, _JOURNAL = "stories_edit_new", "stories_edit_before", "stories_edit.json"   # rc90's edit of the set


_PICTURE = re.compile(r"^story_\d[\w-]*\.(?:jpe?g|png)$")   # a Story picture's file name, as the audit gave it


def about_story(row: Any) -> bool:
    """Whether a record an earlier release kept with a run (an audit finding, a hold, a figure note) is about its Story
    pictures: nothing they lack holds or marks a review any more."""
    if not isinstance(row, dict):
        return False
    surface = str(row.get("surface") or row.get("where") or "")
    return (str(row.get("type") or "").startswith(("story_", "missing_stories")) or row.get("deck") == "stories"
            or surface.startswith("Story frame") or bool(_PICTURE.match(str(row.get("card") or "")))
            or row.get("type") == "text_contrast" and str(row.get("issue") or "").startswith("stories/"))


def _story_row(check: str, row: Any) -> bool:
    """Whether one row of a shared check is certainly about a Story picture. A row that does not say so stands, a
    list's own "and 3 more" included: what it leaves out is not known."""
    if check == "visual_checks":
        return about_story(row)
    return isinstance(row, str) and bool((_STORY_FAULT if check == "drawn_figures" else _STORY_VALUE).search(row))


def _settled(check: Any) -> Any:
    """A shared check without its rows about the Story pictures: it passes when no other finding is left. The check as
    it is when it has none."""
    if not isinstance(check, dict) or check.get("name") not in SHARED_CHECKS:
        return check
    out = dict(check)
    for key in ("detail", "notes"):
        rows = check.get(key)
        if isinstance(rows, list):
            out[key] = [r for r in rows if not _story_row(check["name"], r)]
    if out == check:
        return check
    if not out.get("notes"):
        out.pop("notes", None)
    if check.get("detail") and not out["detail"]:   # only the notes the gate kept apart are left, or nothing
        notes = out.pop("notes", None)
        out.pop("minor", None)
        out.update({"status": "pass", "detail": notes or _SETTLED}, **({"minor": True} if notes else {}))
    return out


def without_checks(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """A release report an earlier release saved, without its checks of the Story pictures and without their rows in
    the checks of the whole episode; any other as it is. The gate itself runs again on the files before anything is
    approved or posted (release.require_release)."""
    checks = (report or {}).get("checks") or []
    kept = [_settled(c) for c in checks if not (isinstance(c, dict) and c.get("name") in CHECKS)]
    if not report or kept == checks:
        return report
    statuses = {c.get("status") for c in kept}
    verdict = "fail" if "fail" in statuses else "needs_review" if "needs_review" in statuses else "pass"
    return {**report, "checks": kept, **({"status": verdict} if "status" in report else {})}


def signed_pairs(payload: dict[str, Any], pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """`pairs` (trace_check.surfaces) with the Story lines of a script an earlier release wrote, where its fact review
    was signed with them: after the cover, before the slides. The review's fingerprint alone reads them."""
    lines = [("story", f"{s.get('kicker', '')} {s.get('line1', '')} {s.get('line2', '')} {s.get('body', '')}")
             for s in payload.get("story_slides") or []]
    lines = [(where, text) for where, text in lines if text.strip()]
    after = ("title", "narration", "caption", "comment", "YouTube title", "description", "carousel caption",
             "on-screen cover")
    at = next((i for i, (where, _) in enumerate(pairs) if where not in after), len(pairs))
    return [*pairs[:at], *lines, *pairs[at:]] if lines else pairs


def cancel_bookings(db: Any) -> int:
    """Cancels every Story booking still open and returns how many. One whose upload had begun and whose process is
    gone is left as of unknown outcome. Each is written once (a booking is settled by it) with a line in the activity
    log, and nobody is asked anything: the open notices of Story bookings are closed too."""
    from .publication_lock import PHOTO_CLAIM_LOCK, exclusive
    done = 0
    for post in db.list_scheduled_posts((*OPEN, db.POSTING_BOOKING)):
        if post["kind"] != KIND:
            continue
        if post["status"] == db.POSTING_BOOKING:
            with exclusive(db.db_path, PHOTO_CLAIM_LOCK + str(post["id"])) as mine:   # not one still uploading
                settled = mine and db.update_scheduled_post(post["id"], "unknown", expect=post["status"], detail={
                    **(post.get("detail") or {}), "error": UNANSWERED})
            said = "was being uploaded when it stopped: outcome unknown"
        else:
            settled = db.update_scheduled_post(post["id"], "cancelled", detail={"reason": REASON},
                                               expect=post["status"])
            said = "cancelled"
        if not settled:   # settled or claimed meanwhile
            continue
        done += 1
        db.record_audit_event("system", username="pipeline", action="Story booking",
                              payload=f"Story booking of run #{db.run_key(post['run_id'])} {said}. {REASON}.")
        log.info("Story booking %s of %s %s: %s.", post["id"], post["run_id"], said, REASON)
    return done


def close_notices(db: Any) -> int:
    """Closes what was still asked about a Story booking (not posted, held, not sure it posted): nothing is left to
    decide about a picture that is gone from both platforms after a day."""
    from . import notifications
    posts = db.list_scheduled_posts(("cancelled", "failed", "unknown", "expired"))
    return notifications.resolve(db, *(f"{key}:{p['id']}" for p in posts if p["kind"] == KIND
                                       for key in ("post-failed", "post-held")))


def settle_edits(db: Any, output_dir: Path) -> int:
    """Finishes the Story picture swaps a stopped rc90 left half way: the set the database's copy names stays, else the
    one before it is put back, so the review approved with it still matches its files. Never raises."""
    done = 0
    for journal in sorted(Path(output_dir).glob(f"run_*/{_JOURNAL}")):
        run_dir = journal.parent
        live, before = run_dir / "stories", run_dir / _BEFORE
        try:
            run = db.get_run(run_dir.name) or {}
            meant = json.loads(journal.read_text(encoding="utf-8")).get("story_slides")
            kept = live.is_dir() and (run.get("script_payload") or {}).get("story_slides") == meant
            if before.is_dir() and not kept:
                if live.is_dir():
                    shutil.rmtree(live)
                before.rename(live)
            shutil.rmtree(before, ignore_errors=True)
            shutil.rmtree(run_dir / _STAGED, ignore_errors=True)
            journal.unlink()
            done += 1
        except (OSError, ValueError, AttributeError) as e:
            log.warning("The unfinished Story edit of %s could not be settled: %s", run_dir.name, e)
    return done


def retire(db: Any, output_dir: Path) -> None:
    """Everything above, when the service starts. Never raises: each step is tried again at the next start."""
    for step in (lambda: settle_edits(db, output_dir), lambda: cancel_bookings(db), lambda: close_notices(db)):
        try:
            step()
        except Exception:  # noqa: BLE001 - never stops startup
            log.exception("A step of retiring Story images did not finish; it is tried again at the next start.")
