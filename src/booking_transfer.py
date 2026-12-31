"""Move future slots and their duplicate protection together after an explicit review."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import booked_version as hold
from . import carousel_lazy, content_ledger, post_schedule, publishable, rehearsal
from .release import ReleaseBlocked

Row = dict[str, Any]
NEED = "Open the new review and approve this version before using the existing slots."


def _candidate(conn: sqlite3.Connection, ticket: Row, run: Row) -> Row:
    """Also compare the actual approval and copy again inside the transaction."""
    root, child = ticket["old"], run["run_id"]
    checked = hold._run(conn, child)
    row = conn.execute("SELECT r.script_payload_json, a.revision, a.telegram_message_id, a.decided_by "
                       "FROM runs r JOIN approvals a USING(run_id) WHERE r.run_id=?", (child,)).fetchone()
    if (not row or not row["decided_by"] or row["decided_by"] == "auto-approve-flag"
            or ticket.get("child") != child or checked.get("status") not in ("approved", "pending_approval")
            or checked["content_format"] != "reel" or checked["topic_id"] != root["topic_id"]
            or checked["decision"] != "approved" or not checked["decision_timestamp"]
            or checked["decision_timestamp"] < ticket["since"]
            or checked["master_video_path"] != run["master_video_path"]
            or json.loads(row["script_payload_json"] or "{}") != run["script_payload"]
            or hold._unsafe(conn, child) or hold._posts(conn, child)):
        raise ReleaseBlocked(NEED)
    master = Path(checked["master_video_path"])
    if (master.is_symlink() or not master.is_file() or not master.stat().st_size
            or master.samefile(root["master_video_path"])
            or master.parent.resolve() == Path(root["master_video_path"]).resolve().parent):
        raise ReleaseBlocked("The new video must have its own complete render and files.")
    state = master.stat()
    return {**checked, **dict(row), "stat": (state.st_ino, state.st_size, state.st_mtime_ns)}


def _slides(run: Row) -> list[str]:
    """Only the replacement's own deck, or a verified plan for making it at its slot."""
    folder = Path(run["master_video_path"]).parent
    if carousel_lazy.planned(folder):
        try:
            stills = carousel_lazy._checked_stills(folder, run["script_payload"])
        except carousel_lazy.CarouselHeld as e:
            raise ReleaseBlocked(f"The new carousel is held because {e}.") from e
        if not stills:
            raise ReleaseBlocked("The new carousel needs real photos.")
        return []
    from .multi_format import CAROUSEL_MIN_SLIDES
    files = carousel_lazy.drawn(folder)
    names = [f"carousel_slide_{n:02d}.jpg" for n in range(1, len(files) + 1)]
    if len(files) < CAROUSEL_MIN_SLIDES or [Path(f).name for f in files] != names:
        raise ReleaseBlocked("The new carousel is missing slides.")
    deck = folder / "carousel"
    if deck.is_symlink() or deck.resolve().parent != folder.resolve() or any(
            Path(f).is_symlink() or Path(f).resolve().parent != deck.resolve()
            or not Path(f).is_file() or not Path(f).stat().st_size for f in files):
        raise ReleaseBlocked("The new carousel has no complete set of slides.")
    return files


def _plan(db: Any, run: Row, platforms: list[str], kind: str) -> content_ledger.PostPlan:
    if kind == "tiktok":
        from . import config
        if not getattr(config, "TIKTOK_POSTS", False):
            raise ReleaseBlocked("TikTok posting is off. The original booking is unchanged.")
        meta = publishable.envelope_metadata(run["script_payload"], publishable.topic_for(db, run["topic_id"]))
        caption = publishable.tiktok_caption(db, run["run_id"], meta)
        if publishable.tiktok_card_privacy(db, run["run_id"]) != config.TIKTOK_PRIVACY_LEVEL:
            raise ReleaseBlocked("The new review used a different TikTok privacy setting.")
        plan = content_ledger.run_plan(db, run["run_id"], "reel", ["tiktok"], caption=caption)
        if not plan:
            raise ReleaseBlocked(hold.CHANGED)
        return plan
    return content_ledger.run_plans(run, platforms, kinds=(kind,))[kind]


def _material(db: Any, ticket: Row, run: Row, platforms: list[str]) -> tuple[list[str], list[tuple]]:
    rows = []
    slides = []
    for post in ticket["posts"]:
        kind = post["kind"]
        if kind == "carousel":
            slides = _slides(run)
        plan = _plan(db, run, platforms, kind)
        if not all(plan.caption_for(platform).strip() for platform in plan.platforms):
            raise ReleaseBlocked(f"Check the new {kind} caption before replacing the booking.")
        verdict = content_ledger.check(db, plan)
        if not verdict.ok:
            raise ReleaseBlocked(str(verdict))
        rows.extend(content_ledger.prepare_entries(plan, "booked", post["id"]))
    return slides, rows


def _replace(conn: sqlite3.Connection, db: Any, ticket: Row, child: str, now: str, slides: list[str]) -> str:
    from . import own_time

    root = ticket["old"]["run_id"]
    due = ""
    for post in ticket["posts"]:
        kind = post["kind"]
        if kind == "reel":
            due = post["due_at"]
        detail = json.loads(post["detail_json"] or "{}")
        keep = {post_schedule.OWN_TIME: post["due_at"]} if (
            post["due_at"] and detail.get(post_schedule.OWN_TIME) == post["due_at"]) else None
        if not conn.execute(
                "UPDATE scheduled_posts SET run_id=?, files_json=?, detail_json=?, updated_at=? "
                "WHERE id=? AND run_id=? AND status=? AND due_at IS ?",
                (child, json.dumps(slides if kind == "carousel" else []), json.dumps(keep) if keep else None,
                 now, post["id"], root, post["status"], post["due_at"])).rowcount:
            raise ReleaseBlocked(hold.CHANGED)
        db._check_topic_booking(conn, child, kind, post["due_at"], post["status"])
        conn.execute("DELETE FROM settings WHERE key=?", (f"{rehearsal.FOUND}{post['id']}",))
        conn.execute("DELETE FROM settings WHERE key=?", (f"{own_time.UNDO}{post['id']}",))
    hold._set(conn, hold.RETURNED + root, child, now)
    hold._finish(conn, ticket, child, now)
    return due


def transfer(coordinator: Any, run: Row, source: str) -> tuple[str, str]:
    """Called with the per-run booking lock after the ordinary release checks. Never upload from this path."""
    db, child = coordinator.db, run["run_id"]
    with db._conn() as conn:
        ticket = hold._ticket(conn, source)
        if not ticket or not hold._unchanged(conn, source, ticket):
            raise ReleaseBlocked(hold.CHANGED)
        candidate = _candidate(conn, ticket, run)
    slides, entries = _material(db, ticket, run, coordinator._ledger_platforms())
    if problem := coordinator._binding_problem(child, require_approval=True, raising=True):
        raise ReleaseBlocked(problem)
    appointments = hold._appointments(ticket["posts"])
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = datetime.now(UTC).isoformat()
        if (hold._active_source(conn, child) != source or hold._ticket(conn, source) != ticket
                or not hold._unchanged(conn, source, ticket) or _candidate(conn, ticket, run) != candidate):
            raise ReleaseBlocked(hold.CHANGED)
        if not hold._future(ticket["posts"], now):
            raise ReleaseBlocked(hold.MISSED)
        due = _replace(conn, db, ticket, child, now, slides)
        content_ledger.write_entries(conn, entries)
    return due, appointments
