"""Hold the original Reel and its followers until another version has passed review.

The booking rows keep their IDs, times, files and owner during a hold. A slot is
still taken. Only the scheduler and changes to those rows are stopped. Upload
claims and changes of owner compare the same data under the database write lock.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HOLD = "replacement-hold:"
SOURCE = "replacement-source:"
RETURNED = "replacement-returned:"
REPLACED = "booking-replaced:"
DECISION = "replacement-decision:"
BOUND = "replacement-owner:"
MOVED = "transferred-booking:"
VERSION = "version-of:"
CONSENT = "replacement-consent"
KINDS = ("reel", "carousel", "tiktok")
STOPPED = ("failed", "cancelled", "rejected", "timed_out", "waiting_research")
CHANGED = "The booking changed. Open Posting again to see the current times. Nothing was replaced."
PAUSED = "This booking is on hold for a new version. Check the original in Posting."
MISSED = "The slot passed during a replacement. Choose a new time in Posting before this goes out."
Row = dict[str, Any]


def _get(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row[0] or "") if row else ""


def _set(conn: sqlite3.Connection, key: str, value: str, now: str) -> None:
    conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)", (key, value, now))


def held(conn: sqlite3.Connection, run: str) -> bool:
    return bool(_get(conn, HOLD + run))


def paused(db: Any, run: str) -> bool:
    return bool(hasattr(db, "get_setting") and db.get_setting(HOLD + run))


class DiscardedCut(ValueError):
    """A booking reversion won the race to resume this version."""


DISCARDED = "This cut has been replaced. Open the current video in Posting to request another version."


def returned(db: Any, run: str) -> str:
    """A discarded cut cannot take over the surviving booking through a retry."""
    if not hasattr(db, "get_setting") or not db.get_setting(RETURNED + run):
        return ""
    return DISCARDED


def recovery(db: Any, run: str) -> tuple[str, Row] | None:
    """Point a stopped replacement to Posting without offering a stale retry or a duplicate topic."""
    if not hasattr(db, "get_setting") or not hasattr(db, "_conn"):
        return None
    if not (db.get_setting(RETURNED + run) or db.get_setting(SOURCE + run)):
        return None
    with db._conn() as conn:
        active = _active_source(conn, run)
        root = active or _get(conn, RETURNED + run)
        if not root:
            return None
        if held(conn, root):
            text = "The booking remains on hold. Check the current version in Posting."
        elif missed_reel(conn, root):
            text = MISSED
        else:
            text = "This replacement is closed. Check the current booking in Posting."
        target = f"cpost:{db.run_key(root)}" if _posts(conn, root) else "cposts:"
    return text, {"text": "Posting", "callback_data": target}


def _ticket(conn: sqlite3.Connection, run: str) -> Row:
    return json.loads(_get(conn, HOLD + run) or "{}")


def may_send(conn: sqlite3.Connection, db: Any, run: str, now: datetime) -> bool:
    """Recheck the pending Reel or a posted Reel that still owes its private-first Short."""
    if blocked(conn, run) or not approved(conn, db, run):
        return False
    if not _get(conn, DECISION + run):
        return True
    from . import post_schedule
    from .short_upload import AHEAD, SHORT_CHANNEL, _mark

    if conn.execute("SELECT 1 FROM publications WHERE run_id=? AND channel=? AND status!='simulated'",
                    (run, SHORT_CHANNEL)).fetchone():
        return False
    if conn.execute("SELECT 1 FROM runs WHERE run_id=? AND status='published'", (run,)).fetchone():
        # A limit can postpone the private upload past the Reel's own slot. Only its designated flow may retry.
        flow, since = _mark(db, run)
        return flow == "private" and since is not None
    slots = conn.execute("SELECT p.due_at FROM scheduled_posts p JOIN runs r ON p.run_id=r.run_id "
                         "WHERE p.run_id=? AND p.kind='reel' AND p.status='pending' AND r.status='scheduled'",
                         (run,)).fetchall()
    try:
        due = post_schedule.booking_time(slots[0][0]) if len(slots) == 1 else None
        return bool(due and now < due <= now + AHEAD)
    except (ValueError, TypeError, OverflowError):
        return False


def posting_blocked(db: Any, run: str, now: datetime | None = None) -> bool:
    if not hasattr(db, "_conn"):
        return paused(db, run)
    with db._conn() as conn:
        return not may_send(conn, db, run, now or datetime.now(UTC))


def mismatched(conn: sqlite3.Connection, post_id: int, run: str, owner: str | None) -> bool:
    """After a transfer the unchanged row ID alone identifies neither the version nor the appointment."""
    moved = _get(conn, MOVED + str(post_id))
    return (owner is not None and owner != run) or bool(moved and (moved != run or owner != run))


def _queued(conn: sqlite3.Connection, run: str) -> bool:
    from .control import MANUAL_QUEUE_KEY, queued_run_id

    try:
        queue = json.loads(_get(conn, MANUAL_QUEUE_KEY) or "[]")
        return any(queued_run_id(entry) == run for entry in queue)
    except (AttributeError, TypeError, ValueError):
        return True


def unqueued(db: Any, run: str) -> bool:
    if not hasattr(db, "_conn"):
        return False
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        root = _active_source(conn, run) or run
        ticket = _ticket(conn, root)
        if (not ticket or ticket["child"] != ("" if root == run else run) or _queued(conn, run)
                or not conn.execute("SELECT 1 FROM runs WHERE run_id=? AND status='regenerate'", (run,)).fetchone()):
            return False
        return _restore(conn, root, ticket, datetime.now(UTC).isoformat())


def review_slot(db: Any, run: str, now: datetime) -> tuple[str | None, str] | None:
    """The approval must promise the very time a successful transfer will book."""
    if not run or not hasattr(db, "_conn") or not hasattr(db, "get_setting") or not db.get_setting(SOURCE + run):
        return None
    with db._conn() as conn:
        root = _active_source(conn, run)
        if not root:
            return None
        ticket = _ticket(conn, root)
        if not _future(ticket["posts"], now.isoformat()):
            return None, MISSED
        return next(p["due_at"] for p in ticket["posts"] if p["kind"] == "reel"), ""


def cancel_stamp(db: Any, post: Row) -> str:
    """An earlier confirmation with just the row number cannot cancel a successor."""
    if not hasattr(db, "get_setting") or not db.get_setting(MOVED + str(post["id"])):
        return ""
    return str(db.run_key(post["run_id"]))


def _proof(path: str | None) -> str:
    from .credits import sha256_file

    if not path:
        return ""
    try:
        item = Path(path)
        if item.is_file() and not item.is_symlink() and item.stat().st_size:
            return sha256_file(item)
    except (OSError, ValueError):
        pass
    return ""


def _rehearsed(conn: sqlite3.Connection, posts: list[Row]) -> bool:
    from .rehearsal import FOUND

    for post in posts:
        try:
            if json.loads(_get(conn, FOUND + str(post["id"])) or "{}").get("problem"):
                return False
        except (ValueError, AttributeError):
            return False
    return True


def _run(conn: sqlite3.Connection, run: str) -> Row:
    row = conn.execute("SELECT r.run_id, r.status, r.content_format, r.master_video_path, r.topic_id, "
                       "r.script_payload_json, a.decision, a.decision_timestamp, a.revision, a.telegram_message_id, "
                       "a.decided_by "
                       "FROM runs r JOIN approvals a "
                       "ON r.run_id=a.run_id AND r.topic_id=a.topic_id WHERE r.run_id=?", (run,)).fetchone()
    if not row:
        return {}
    result = dict(row)
    payload = result.pop("script_payload_json") or ""
    result.update(copy_hash=hashlib.sha256(payload.encode()).hexdigest(), master_hash=_proof(row["master_video_path"]))
    return result


def _unsafe(conn: sqlite3.Connection, run: str) -> bool:
    if _get(conn, "run_mode:" + run) == "dry_run" or _get(conn, "promoted:" + run):
        return True
    # An independently approved Facebook text post or photo card can finish on the same run during the
    # hold. Ignore only those two receipts. A legacy or unidentified channel still blocks the Reel.
    if conn.execute("SELECT 1 FROM publications WHERE run_id=? AND status IN ('unknown','published') "
                    "AND COALESCE(channel,'') NOT IN ('upload-post:fb_text','upload-post:fb_photo')",
                    (run,)).fetchone():
        return True
    from .short_upload import MARK_PREFIX, has_upload_record
    return has_upload_record(conn, run) or bool(_get(conn, MARK_PREFIX + run))


def _posts(conn: sqlite3.Connection, run: str) -> list[Row]:
    return [dict(r) for r in conn.execute(
        "SELECT id, kind, due_at, status, detail_json, files_json FROM scheduled_posts "
        "WHERE run_id=? AND kind IN ('reel','carousel','tiktok') AND status <> 'cancelled' ORDER BY id", (run,))]


def _future(posts: list[Row], now: str) -> bool:
    from .post_schedule import booking_time

    for post in posts:
        if post["kind"] == "carousel":
            if post["status"] != "waiting":
                return False
            if not post["due_at"]:
                continue
        elif post["status"] != "pending":
            return False
        try:
            due = booking_time(post["due_at"])
        except (TypeError, ValueError):
            return False
        if due is None or due <= datetime.fromisoformat(now):
            return False
    return True


def _owns_topic(conn: sqlite3.Connection, old: Row, child: str = "") -> bool:
    """A hold covers just the original and its replacement, never an unrelated owner of the same topic."""
    topic, root = old["topic_id"], old["run_id"]
    who = conn.execute("SELECT last_run_id, status FROM topics WHERE id=?", (topic,)).fetchone()
    if not who or who["status"] in ("published", "publish_unknown"):
        return False
    if who["last_run_id"] not in (root, child) and not (
            child and who["last_run_id"] and _get(conn, RETURNED + who["last_run_id"]) == root
            and _get(conn, VERSION + child) == who["last_run_id"]):
        return False
    return not conn.execute(
        "SELECT 1 FROM runs r WHERE r.topic_id=? AND r.run_id NOT IN (?,?) AND ("
        "r.status IN ('publishing','scheduled','publish_unknown','producing','pending_approval','approved') "
        "OR EXISTS (SELECT 1 FROM scheduled_posts p WHERE p.run_id=r.run_id "
        "AND COALESCE(p.kind,'') NOT IN ('fb_text','fb_photo') AND p.status IN "
        "('pending','waiting','posting','unknown','blocked')) OR (r.status='published' AND "
        "r.rowid>(SELECT rowid FROM runs WHERE run_id=?)))", (topic, root, child, root)).fetchone()


def _signature(conn: sqlite3.Connection, run: str, now: str) -> Row | None:
    old = _run(conn, run)
    if (old.get("status") != "scheduled" or old.get("content_format") != "reel" or old["decision"] != "approved"
            or not old["decision_timestamp"] or not old["master_hash"]
            or held(conn, run) or _unsafe(conn, run) or not _same_decision(conn, run)):
        return None
    posts = _posts(conn, run)
    if not _rehearsed(conn, posts):
        return None
    kinds = [p["kind"] for p in posts]
    if "tiktok" in kinds:
        from . import config
        if not getattr(config, "TIKTOK_POSTS", False):
            return None
    if "carousel" in kinds:
        from .slide_fix import KEY
        correction = json.loads(_get(conn, KEY + run) or "{}")
        if correction.get("new") or correction.get("used"):
            return None
    if "reel" not in kinds or len(set(kinds)) != len(kinds) or not _future(posts, now):
        return None
    if not _owns_topic(conn, old):
        return None
    return {"old": old, "posts": posts}


def offer(db: Any, run: str) -> Row | None:
    """Posted, legacy, unsafe and failed rehearsal paths never offer a future-slot confirmation."""
    from .rehearsal import would_not_post

    if not hasattr(db, "_conn"):
        return None
    with db._conn() as conn:
        plan = _signature(conn, run, datetime.now(UTC).isoformat())
    from .telegram_state import publication_problem
    if (plan and not publication_problem(db, run, require_approval=True)
            and not any(would_not_post(db, p["id"]) for p in plan["posts"])
            and _future(plan["posts"], datetime.now(UTC).isoformat())):
        return plan
    return None


def remedy(db: Any, run: str, *, conn: sqlite3.Connection | None = None) -> Row | None:
    """Bind a cancellation to exactly one blocked Reel or to an unbooked legacy approval."""
    from .posting_view import legacy_new_version
    from .rehearsal import FOUND
    from .short_upload import MARK_PREFIX, has_upload_record

    if not hasattr(db, "_conn"):
        return None
    if conn is None:
        with db._conn() as reader:
            reader.execute("BEGIN")
            return remedy(db, run, conn=reader)
    if held(conn, run) or has_upload_record(conn, run) or _get(conn, MARK_PREFIX + run):
        return None
    old = conn.execute("SELECT r.status, r.updated_at, r.topic_id, r.master_video_path, "
                       "a.decision, a.decision_timestamp, a.revision, a.telegram_message_id "
                       "FROM runs r LEFT JOIN approvals a ON r.run_id=a.run_id "
                       "WHERE r.run_id=?", (run,)).fetchone()
    if not old or old["status"] not in ("scheduled", "simulated", "approved"):
        return None
    posts = _posts(conn, run)
    if any(post["status"] in ("published", "posting", "unknown") for post in posts):
        return None
    reels = [p for p in posts if p["kind"] == "reel" and p["status"] in ("blocked", "pending", "waiting")]
    check = ""
    if reels:
        if len(reels) != 1:
            return None
        reel = reels[0]
        check = _get(conn, FOUND + str(reel["id"]))
        try:
            problem = json.loads(check or "{}").get("problem")
        except (ValueError, AttributeError):
            return None
        if reel["status"] != "blocked" and not (reel["status"] == "pending" and problem):
            return None
    elif not legacy_new_version(db, run):
        return None
    return {"remedy": "blocked" if reels else "unbooked", "state": dict(old), "appointments": posts,
            "rehearsal": check, "master_hash": _proof(old["master_video_path"])}


def replacement(db: Any, run: str) -> Row | None:
    """The same confirmation cannot switch between keeping and cancelling the appointment."""
    return offer(db, run) or remedy(db, run)


def send_back(conn: sqlite3.Connection, run: str, plan: Row) -> None:
    """Record the reason and send the run back in the transaction cancelling its verified appointments."""
    blocked = plan["remedy"] == "blocked"
    if blocked:
        post = next(p for p in plan["appointments"] if p["kind"] == "reel"
                    and p["status"] in ("pending", "blocked"))
        problem = json.loads(plan["rehearsal"] or "{}").get("problem")
        reasons = json.loads(post["detail_json"] or "{}").get("reasons") or ([problem] if problem else [])
    else:
        reasons = ["Approved before the review proof existed; made again for a fresh review"]
    facts = any(str(r).startswith("Fact check") for r in reasons)
    prefix = "Blocked at its posting slot: " if blocked else "Held before posting: "
    note = prefix + "; ".join(map(str, reasons))[:500]
    now = datetime.now(UTC).isoformat()
    # An early upload may already have selected this run and be waiting for its lock.
    _set(conn, REPLACED + run, "1", now)
    _set(conn, "promoted:" + run, "", now)
    _set(conn, "decision_reason:" + run, json.dumps({
        "reason": "facts" if facts else "other", "decision": "regenerate", "text": "" if facts else note}), now)
    conn.execute("UPDATE runs SET status='regenerate', updated_at=?, error=NULL WHERE run_id=?", (now, run))


def reserve(db: Any, run: str, plan: Row) -> str | None:
    from .publication_lock import exclusive
    from .short_upload import UPLOAD_LOCK

    with exclusive(db.db_path, UPLOAD_LOCK) as free:
        if not free:
            return "A Short is being prepared. Try again when that upload has finished."
        with db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = datetime.now(UTC).isoformat()
            from .telegram_state import publication_problem
            if _signature(conn, run, now) != plan or publication_problem(db, run, require_approval=True):
                return CHANGED
            now = datetime.now(UTC).isoformat()
            if not _future(plan["posts"], now):
                return MISSED
            why = "decision_reason:" + run
            ticket = {**plan, "child": "", "since": now, "reason": _get(conn, why)}
            _set(conn, HOLD + run, json.dumps(ticket), now)
            _set(conn, why, json.dumps({"decision": "regenerate", "reason": "other",
                                      "text": "Make another version for the existing posting time."}), now)
            conn.execute("UPDATE runs SET status='regenerate', updated_at=? WHERE run_id=?", (now, run))
    return None

def _active_source(conn: sqlite3.Connection, run: str) -> str:
    source = _get(conn, SOURCE + run)
    return source if source and _ticket(conn, source).get("child") == run else ""


def missed(row: Any) -> bool:
    """Only a new time can release an appointment that passed during the hold."""
    if row["status"] != "blocked":
        return False
    try:
        detail = json.loads(row["detail_json"] or "{}")
        return bool(detail.get("missed_replacement"))
    except (TypeError, ValueError, AttributeError):
        return True


def missed_reel(conn: sqlite3.Connection, run: str) -> bool:
    return any(missed(p) for p in conn.execute(
        "SELECT status, detail_json FROM scheduled_posts WHERE run_id=? AND kind='reel' AND status='blocked'",
        (run,)))


def rebooking(row: Any, status: str, due: str | None) -> bool:
    if status in ("cancelled", "expired"):
        return True
    if row["kind"] != "reel" or status != "pending" or not due or due == row["due_at"]:
        return False
    return _future([{"kind": "reel", "status": status, "due_at": due}], datetime.now(UTC).isoformat())


def rebook_followers(conn: sqlite3.Connection, db: Any, run: str, due: str, now: str) -> None:
    """Book again also releases this hold's linked rows, preserving their files and IDs."""
    from . import post_schedule

    slot = datetime.fromisoformat(due)
    for row in _posts(conn, run):
        if row["kind"] == "reel" or not missed(row):
            continue
        kind = row["kind"]
        status, when = "waiting", None
        if kind in post_schedule.TIMED_FOLLOWERS:
            status = "pending"
            when = post_schedule.follower_time(kind, slot).astimezone(UTC).isoformat()
        db._check_topic_booking(conn, run, kind, when, status)
        detail = {"rebooked_from": "blocked", "was": json.loads(row["detail_json"])}
        conn.execute("UPDATE scheduled_posts SET status=?, due_at=?, detail_json=?, updated_at=? WHERE id=?",
                     (status, when, json.dumps(detail), now, row["id"]))


def blocked(conn: sqlite3.Connection, run: str) -> bool:
    """Neither an old card nor a newer one can post directly during a replacement."""
    return (held(conn, run) or bool(_active_source(conn, run)) or bool(_get(conn, RETURNED + run))
            or bool(_get(conn, REPLACED + run)) or missed_reel(conn, run))


def started(conn: sqlite3.Connection, parent: str, run: str, now: str) -> bool:
    """Link a reserved successor atomically. False leaves the request to ordinary review recovery."""
    root = _active_source(conn, parent) or parent
    ticket = _ticket(conn, root)
    if not ticket:
        if _get(conn, RETURNED + parent) or (_run(conn, parent).get("status") == "scheduled" and _posts(conn, parent)):
            raise ValueError(CHANGED)
        return False
    row = conn.execute("SELECT topic_id FROM runs WHERE run_id=?", (run,)).fetchone()
    if (ticket["child"] != ("" if parent == root else parent) or row[0] != ticket["old"]["topic_id"]
            or _get(conn, "run_mode:" + run) == "dry_run"):
        raise ValueError(CHANGED)
    if parent != root:
        previous = _run(conn, parent)
        if previous.get("status") != "regenerate" or previous["decision"] != "regenerate":
            raise ValueError(CHANGED)
        _set(conn, RETURNED + parent, root, now)
    ticket.update(child=run, since=now)
    _set(conn, HOLD + root, json.dumps(ticket), now)
    _set(conn, SOURCE + run, root, now)
    return True


def _unchanged(conn: sqlite3.Connection, root: str, ticket: Row) -> bool:
    old = _run(conn, root)
    return (old == {**ticket["old"], "status": "regenerate"} and not _unsafe(conn, root)
            and _same_decision(conn, root)
            and Path(old["master_video_path"]).is_file() and _rehearsed(conn, ticket["posts"])
            and _posts(conn, root) == ticket["posts"] and _owns_topic(conn, old, ticket["child"]))


def bind_decision(conn: sqlite3.Connection, root: str, owner: str, now: str) -> None:
    """Bind a booking to its exact approval, including a trial approval in the disposable rehearsal copy."""
    proof = _approval(conn, owner)
    if not proof:
        raise ValueError(CHANGED)
    _set(conn, BOUND + owner, root, now)
    _set(conn, DECISION + owner, proof, now)


def _finish(conn: sqlite3.Connection, ticket: Row, owner: str, now: str) -> None:
    old = ticket["old"]
    root = old["run_id"]
    conn.execute("DELETE FROM settings WHERE key=?", (HOLD + root,))
    bind_decision(conn, root, owner, now)
    _set(conn, "decision_reason:" + root, ticket["reason"], now)
    conn.execute("UPDATE runs SET status='scheduled', updated_at=? WHERE run_id=?", (now, owner))
    conn.execute("UPDATE topics SET status='scheduled', last_run_id=?, updated_at=? WHERE id=?",
                 (owner, now, old["topic_id"]))


def _restore(conn: sqlite3.Connection, root: str, ticket: Row, now: str) -> bool:
    if not _unchanged(conn, root, ticket):
        return False
    run = ticket["child"]
    if run and (_unsafe(conn, run) or _posts(conn, run)):
        return False
    # Never move backwards from the caller’s observation, including after a clock correction.
    now = max(datetime.fromisoformat(now), datetime.now(UTC)).isoformat()
    if not _future(ticket["posts"], now):
        # No late upload and no silent move to another slot. All the old files and times remain on record.
        for p in ticket["posts"]:
            detail = json.loads(p["detail_json"] or "{}")
            detail.update(missed_replacement=True, reason=MISSED, reasons=[MISSED])
            conn.execute("UPDATE scheduled_posts SET status='blocked', detail_json=?, updated_at=? WHERE id=?",
                         (json.dumps(detail), now, p["id"]))
    if run:
        _set(conn, RETURNED + run, root, now)
        # Capture can be interrupted between recording the approval and saving the review panel.
        # Retire only an unanswered draft. A late tap must never grant it a decision.
        from .version_review import UNDELIVERED
        if conn.execute("UPDATE approvals SET decision='timeout', decision_timestamp=?, "
                          "decided_by='replacement not delivered', revision=revision+1 "
                          "WHERE run_id=? AND decision='pending' AND telegram_message_id IS NULL "
                          "AND EXISTS (SELECT 1 FROM settings WHERE key=?)",
                          (now, run, UNDELIVERED + run)).rowcount:
            conn.execute("UPDATE runs SET status='failed', updated_at=?, error=? "
                         "WHERE run_id=? AND status='pending_approval'",
                         (now, "The replacement did not reach review.", run))
        conn.execute("DELETE FROM settings WHERE key=?", (UNDELIVERED + run,))
    _finish(conn, ticket, root, now)
    return True


def reserved_source(conn: sqlite3.Connection, run: str) -> str | None:
    """Only a current replacement may reach review beside the exact appointments it will inherit."""
    root = _active_source(conn, run)
    if root and _unchanged(conn, root, _ticket(conn, root)):
        return root
    return None


def replacing(conn: sqlite3.Connection, run: str) -> bool:
    """An active booking, including a second replacement, owns its own recovery decision."""
    return bool(_active_source(conn, run))


def stopped(conn: sqlite3.Connection, run: str, now: str) -> bool:
    source = _active_source(conn, run)
    return bool(source and _restore(conn, source, _ticket(conn, source), now))


def unstarted(db: Any, root: str) -> bool:
    """Only an attempt that has not produced a run can be rolled back here."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        ticket = _ticket(conn, root)
        return bool(ticket and not ticket["child"] and _restore(conn, root, ticket, datetime.now(UTC).isoformat()))


def discarded(conn: sqlite3.Connection, run: str) -> bool:
    """The surviving owner can change again. A discarded version never owns the topic again."""
    return bool(_get(conn, RETURNED + run))


def _approval(conn: sqlite3.Connection, run: str) -> str:
    """Keep the precise decision that allowed the original or its approved successor to own the appointments."""
    row = conn.execute("SELECT a.topic_id, a.revision, a.decision_timestamp, a.decided_by, a.telegram_message_id "
                       "FROM approvals a JOIN runs r ON r.run_id=a.run_id AND r.topic_id=a.topic_id "
                       "WHERE a.run_id=? AND a.decision='approved'", (run,)).fetchone()
    return json.dumps(list(row)) if row else ""


def _same_decision(conn: sqlite3.Connection, run: str) -> bool:
    saved = _get(conn, DECISION + run)
    if saved:
        return saved == _approval(conn, run)
    # Legacy appointments have no saved proof. A known replacement must never fall back to that path.
    return not conn.execute(
        "SELECT 1 FROM settings WHERE key IN (?,?,?) OR (value=? AND key LIKE ?) LIMIT 1",
        (DECISION + run, BOUND + run, SOURCE + run, run, MOVED + "%")).fetchone()


def approved(conn: sqlite3.Connection, db: Any, run: str) -> bool:
    """Compare the exact decision and verify the reviewed files before any claim for a changed booking."""
    from .telegram_state import publication_problem

    return _same_decision(conn, run) and (
        not _get(conn, DECISION + run) or not publication_problem(db, run, require_approval=True))


def owner(db: Any, run: str) -> str:
    if not hasattr(db, "_conn"):
        return ""
    with db._conn() as conn:
        return _active_source(conn, run)


def _appointments(posts: list[Row]) -> str:
    from .posting_view import _at

    names = {"reel": "Reel", "carousel": "Carousel", "tiktok": "TikTok"}
    return "\n".join(f'{names[p["kind"]]} · {_at(p["due_at"]) if p["due_at"] else "waiting for a slot"}'
                     for p in posts)


def confirmation(db: Any, run: str, plan: Row) -> tuple[str, list[list[Row]]]:
    import html

    from .control import issue_consent
    token = issue_consent(db, CONSENT, run, plan, exclusive=True)
    key = db.run_key(run)
    text = (f"♻️ <b>Hold these bookings and make another version?</b>\n{html.escape(db.run_label(run))}\n\n"
            f"{html.escape(_appointments(plan['posts']))}\n\n"
            "These posts wait while the new video is made and reviewed. Approve it to use these times. "
            "If the attempt fails or you reject it, the original keeps its future slots. "
            "If a time passes, neither version goes out until you choose a new time.")
    return text, [[{"text": "Hold and make it", "callback_data": f"newversion:{key}:{token}"}],
                  [{"text": "Keep the original", "callback_data": f"v2.keepbookno:{key}:{token}"}]]


def _choice(conn: sqlite3.Connection, root: str) -> Row | None:
    """Bind giving up this pending cut to its exact delivery. Active renders use their own Cancel run."""
    ticket = _ticket(conn, root)
    child = ticket.get("child")
    if not child or _queued(conn, child) or not _unchanged(conn, root, ticket):
        return None
    approval = _run(conn, child)
    if approval.get("status") != "pending_approval" or approval["decision"] not in ("pending", "timeout"):
        return None
    return {"ticket": ticket, "review": approval}


def _current_choice(db: Any, run: str) -> Row | None:
    with db._conn() as conn:
        return _choice(conn, run)


def keep(db: Any, command: str, args: str) -> tuple[str, list[list[Row]]]:
    from .control import issue_consent, take_consent

    ref, _, token = args.partition(":")
    run = db.resolve_run(ref)
    back = [[{"text": "← Posting", "callback_data": "cposts:"}]]
    if command == "v2.keepbookno":
        # Dismiss only this invitation. A more recent screen keeps its own token.
        warning = take_consent(db, CONSENT, run, token, lambda: replacement(db, run))
        return warning or "The original booking stays as it is.", back
    key = db.run_key(run)
    plan = _current_choice(db, run)
    if not plan:
        return CHANGED, back
    namespace = "keep-booked-original"
    if command == "v2.keepbookask":
        token = issue_consent(db, namespace, run, plan, exclusive=True)
        if not token:
            return CHANGED, back
        text = ("Keep the original video and close the replacement review? This rejects only the new cut. "
                "If the original slot has passed, choose Book again in Posting.")
        return text, [[{"text": "Keep original and close review", "callback_data": f"v2.keepbook:{key}:{token}"}],
                      [{"text": "Leave on hold", "callback_data": f"v2.holdbook:{key}:{token}"}]]
    warning = take_consent(db, namespace, run, token, lambda: plan)
    if warning or command != "v2.keepbook":
        return warning or "The original booking remains on hold.", back
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = datetime.now(UTC).isoformat()
        if _choice(conn, run) != plan or not _restore(conn, run, plan["ticket"], now):
            return CHANGED, back
        child = plan["review"]["run_id"]
        conn.execute("UPDATE approvals SET decision='rejected', decision_timestamp=?, decided_by='kept original', "
                     "revision=revision+1, telegram_message_id=NULL WHERE run_id=?", (now, child))
        conn.execute("UPDATE runs SET status='rejected', updated_at=? WHERE run_id=?", (now, child))
        missed_slot = missed_reel(conn, run)
    if missed_slot:
        return MISSED, back
    return "The original keeps its future bookings. The replacement review is closed.", back


def status(db: Any, run: str) -> tuple[str, list[list[Row]]]:
    import html

    data = json.loads(db.get_setting(HOLD + run) or "{}")
    text = (f"<b>{html.escape(db.run_name(run))} · on hold</b>\n"
            f"{html.escape(_appointments(data.get('posts', [])))}\n\n"
            "Waiting for another version. No post in this list will go out during the hold.")
    buttons = []
    if child := data.get("child"):
        buttons.append([{"text": "Open the new version", "callback_data": f"chist:{db.run_key(child)}"}])
        if _current_choice(db, run):
            buttons.append([{"text": "Keep the original instead",
                             "callback_data": f"v2.keepbookask:{db.run_key(run)}"}])
    buttons.append([{"text": "← Posting", "callback_data": "cposts:"}])
    return text, buttons


def reconcile(db: Any, grace: int, owned: Any) -> list[str]:
    """Return an abandoned hold once the normal worker grace and any wait for sources have ended."""
    from .control import regeneration_starting, version_wait

    with db._conn() as conn:
        holds = {row[0][len(HOLD):]: json.loads(row[1]) for row in conn.execute(
            "SELECT key, value FROM settings WHERE key GLOB ?", (HOLD + "*",))}
    released = []
    for root, ticket in holds.items():
        child = ticket["child"]
        run = child or root
        state = db.get_run(run)
        interrupted = bool(child and state and state["status"] == "pending_approval" and not db.get_approval(run))
        if (not state or (not interrupted and state["status"] not in (*STOPPED, "regenerate")) or owned(db, run)
                or version_wait(db, run) or regeneration_starting(db, state)):
            continue
        now = datetime.now(UTC)
        if (now - datetime.fromisoformat(state["updated_at"])).total_seconds() < grace:
            continue
        with db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if (not _queued(conn, run) and _ticket(conn, root) == ticket and conn.execute(
                    "SELECT 1 FROM runs WHERE run_id=? AND status=? AND updated_at=?",
                    (run, state["status"], state["updated_at"])).fetchone()
                    and (not interrupted or not conn.execute(
                        "SELECT 1 FROM approvals WHERE run_id=?", (run,)).fetchone())
                    and _restore(conn, root, ticket, now.isoformat())):
                if interrupted:
                    conn.execute("UPDATE runs SET status='failed', updated_at=?, error=? WHERE run_id=?",
                                 (now.isoformat(), "The replacement did not reach review.", run))
                released.append(root)
    return released
