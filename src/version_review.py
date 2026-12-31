"""Keep a finished review recoverable while the requested replacement is being made.

All writes run in the same SQLite transaction as the event they accompany.
Only a review actually sent back by the operator owns a return ticket. A failed
or rejected episode and a blocked booking are different workflows.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import booked_version
from .db import REVIEW_CLAIM_PREFIX, REVIEW_RESET_PREFIX, REVIEW_STALE_PREFIX, REVIEW_WINDOW_MOST

log = logging.getLogger(__name__)
PREFIX = "replacement-review:"
VERSION = "version-of:"
UNDELIVERED = "replacement-awaiting-panel:"
STOPPED = ("failed", "timed_out", "cancelled", "waiting_research")


def _ticket(conn: sqlite3.Connection, source: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (PREFIX + source,)).fetchone()
    return row["value"] if row else None


def _save(conn: sqlite3.Connection, source: str, state: str, now: str) -> None:
    conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                 (PREFIX + source, state, now))


def _original(conn: sqlite3.Connection, run: str) -> str | None:
    row = conn.execute("SELECT s.run_id FROM settings x JOIN runs s ON s.run_id=x.value "
                       "JOIN runs r ON r.topic_id=s.topic_id AND s.rowid<r.rowid "
                       "WHERE x.key=? AND r.run_id=?", (VERSION + run, run)).fetchone()
    return row["run_id"] if row else None


def _sent_back(conn: sqlite3.Connection, source: str) -> sqlite3.Row | None:
    return conn.execute("SELECT r.master_video_path, r.topic_id, a.created_at, a.expires_at, a.revision "
                        "FROM runs r JOIN approvals a ON a.run_id=r.run_id AND a.topic_id=r.topic_id "
                        "WHERE r.run_id=? AND r.status='regenerate' AND a.decision='regenerate'", (source,)).fetchone()


def return_topic(conn: sqlite3.Connection, topic: str, run: str, now: str, *, unclaimed: bool = False) -> bool:
    """Only the latest worker can give its topic back, and no live booking or receipt can be discarded."""
    if not topic or posting(conn, run, retry=True):
        return False
    return bool(conn.execute(
        "UPDATE topics SET status='queued', last_run_id=?, updated_at=? WHERE id=? "
        "AND (status='in_production' OR (? AND status='queued')) "
        "AND (last_run_id=? OR (? AND COALESCE(last_run_id, '')='')) "
        "AND ?=(SELECT run_id FROM runs WHERE topic_id=topics.id ORDER BY rowid DESC LIMIT 1)",
        (run, now, topic, unclaimed, run, unclaimed, run)).rowcount)


# The publication path can claim a Reel before a receipt is written. A worker can also die after sending
# it. Neither case makes the episode available for production. The two independent Facebook post kinds
# have their own consent, even when an old booking shares this run id. Unknown channels stay protected.
_ACTIVE = """(
    r.status IN ('scheduled','publishing','publish_unknown','published')
    OR EXISTS (SELECT 1 FROM settings x WHERE x.key='not_posted:' || r.run_id AND x.value IN ('open','retrying'))
)"""
_BOOKED = """p.run_id=r.run_id AND p.status NOT IN ('cancelled','expired')
             AND COALESCE(p.kind,'') NOT IN ('fb_text','fb_photo')"""
_IN_FLIGHT = f"""({_ACTIVE} OR EXISTS (SELECT 1 FROM scheduled_posts p WHERE {_BOOKED}))"""
_COMMITTED = f"""({_IN_FLIGHT}
    OR EXISTS (SELECT 1 FROM publications p WHERE p.run_id=r.run_id AND p.status IN ('published','unknown')
               AND COALESCE(p.channel,'') NOT IN ('upload-post:fb_text','upload-post:fb_photo'))
)"""


_FAILED_SEND = """(
    EXISTS (SELECT 1 FROM settings s WHERE s.key='post-failed-run:' || r.run_id AND s.value!='')
    OR EXISTS (SELECT 1 FROM publications p WHERE p.run_id=r.run_id
               AND p.status NOT IN ('simulated','dry_run') AND instr(p.channel,':')=0
               AND p.channel NOT IN ('dry-run','youtube-shorts'))
)"""


def _committed(conn: sqlite3.Connection, source: str, *, retry: bool = False) -> bool:
    predicate = f"({_COMMITTED} OR {_FAILED_SEND})" if retry else _COMMITTED
    return conn.execute(f"SELECT 1 FROM runs r WHERE r.run_id=? AND {predicate}", (source,)).fetchone() is not None


# A human answer to an uncertain Reel only covers the earlier Reel receipts on this run.
# A Short, a follower, a future upload or proof of delivery still has to be reconciled.
_REEL_CHANNELS = {"coordinator", "upload-post", "instagram-graph", "facebook-page", "facebook", "instagram"}
_REQUEUED = "queue-after-failed-post:"


def record_return(conn: sqlite3.Connection, run: str, now: str) -> None:
    """Remember exactly which receipts existed at the operator's decision under the writer lock."""
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value, updated_at) "
        "SELECT ?, CAST(COALESCE(MAX(id),0) AS TEXT), ? FROM publications WHERE run_id=?",
        (_REQUEUED + run, now, run))


def later_failure(conn: sqlite3.Connection, run: str) -> None:
    """A slot, retry result or marker can be rewritten in the same clock tick, even with identical data."""
    conn.execute("UPDATE settings SET value='changed' WHERE key=?", (_REQUEUED + run,))


def requested_again(conn: sqlite3.Connection, topic: str, now: str) -> None:
    """An explicit return from Failed permits a fresh run, never a replay of the failed send."""
    run = conn.execute("SELECT run_id FROM runs WHERE topic_id=? AND status='failed' "
                       "AND rowid=(SELECT MAX(rowid) FROM runs WHERE topic_id=?)", (topic, topic)).fetchone()
    if run:
        record_return(conn, run["run_id"], now)


def _proof(payload: str) -> bool:
    """An ID, address or known positive result outweighs an otherwise uncertain upload."""
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return True
    if not isinstance(data, dict):
        return True
    ok = data.get("ok")
    return bool(data.get("post_urls") or data.get("post_ids") or data.get("post_id") or data.get("url")
                or (any(ok.values()) if isinstance(ok, dict) else ok))


def _targets(data: dict) -> set[str]:
    targets = data.get("platforms")
    if isinstance(targets, list) and all(isinstance(p, str) and p for p in targets):
        return set(targets)
    return set()


def _answered_retry(row: sqlite3.Row) -> tuple[int, set[str]]:
    """A negative answer covers the following provider receipts on these destinations up to this id."""
    data = json.loads(row["response_payload_json"])  # _proof has already rejected unreadable records
    end = data.get("not_posted_to")
    if type(end) is int and end > row["id"] and data.get("retry"):
        return end, _targets(data)
    return 0, set()


def _queue_posting(conn: sqlite3.Connection, run: str) -> bool:
    if not _committed(conn, run, retry=True):
        return False
    choice = conn.execute("SELECT value, updated_at FROM settings WHERE key=?", (_REQUEUED + run,)).fetchone()
    last_receipt = None
    if choice:
        if not str(choice["value"]).isdecimal():
            return True
        last_receipt = int(choice["value"])
    else:
        # A return on an earlier release only has its date and the operator's negative answer.
        choice = conn.execute("SELECT updated_at FROM settings WHERE key=? AND value='requeued'",
                              ("not_posted:" + run,)).fetchone()
        if not choice:
            return True
    # An operator may put a failed scheduled Reel back in the queue. Only its already
    # failed slot is covered. Keep current appointments and all other kinds protected.
    if conn.execute(f"SELECT 1 FROM runs r WHERE r.run_id=? AND ({_ACTIVE} OR EXISTS ("
                    f"SELECT 1 FROM scheduled_posts p WHERE {_BOOKED} AND NOT ("
                    "COALESCE(p.kind,'')='reel' AND p.status='failed' AND COALESCE(p.updated_at,'')!='' "
                    "AND p.updated_at<=?)))", (run, choice["updated_at"])).fetchone():
        return True
    if conn.execute("SELECT 1 FROM settings WHERE key=? AND value!='' AND updated_at>?",
                    ("post-failed-run:" + run, choice["updated_at"])).fetchone():
        return True
    answered = conn.execute(
        "SELECT MAX(id) FROM publications WHERE run_id=? AND channel='manual-confirmation' AND status='not_posted' "
        "AND EXISTS (SELECT 1 FROM settings WHERE key=? AND value='requeued')",
        (run, "not_posted:" + run)).fetchone()[0]
    through, targets = 0, set()
    for row in conn.execute("SELECT * FROM publications WHERE run_id=? AND status NOT IN ('simulated','dry_run') "
                            "ORDER BY id", (run,)):
        channel, status = row["channel"] or "", row["status"]
        if channel in ("upload-post:fb_text", "upload-post:fb_photo"):
            continue
        if status == "published":
            return True
        if last_receipt is not None and row["id"] > last_receipt and (
                status == "unknown" or (":" not in channel and channel not in ("youtube-shorts", "dry-run"))):
            return True
        if status == "unknown":
            if channel not in _REEL_CHANNELS or _proof(row["response_payload_json"]):
                return True
            if answered and row["id"] < answered:
                continue
            sent = _targets(json.loads(row["response_payload_json"]))
            if row["id"] > through or not sent or not sent <= targets:
                return True
        elif ":" not in channel and channel not in ("manual-confirmation", "dry-run", "youtube-shorts"):
            if (row["created_at"] > choice["updated_at"] or status != "failed"
                    or channel not in _REEL_CHANNELS | {"reel-retry"} or _proof(row["response_payload_json"])):
                return True
            if channel == "reel-retry":
                through, targets = _answered_retry(row)
    return False


def _root(conn: sqlite3.Connection, run: str) -> str:
    """Each link goes to a smaller rowid on the same topic. Include intervening failed attempts."""
    while source := _original(conn, run):
        run = source
    return run


def queue_posting(conn: sqlite3.Connection, run: str) -> bool:
    """Keep the current version, its ancestors and siblings separate from an older, unrelated episode."""
    rows = conn.execute("SELECT r.run_id FROM runs r JOIN runs a ON r.topic_id=a.topic_id "
                        "JOIN runs b ON r.topic_id=b.topic_id WHERE a.run_id=? AND b.run_id=? "
                        "AND r.rowid BETWEEN a.rowid AND b.rowid", (_root(conn, run), run))
    return any(_queue_posting(conn, row[0]) for row in rows)


POSTING = "This video or its earlier version has a booking or an upload. Check Posting before trying again."


def posting(conn: sqlite3.Connection, run: str, *, retry: bool = False) -> bool:
    """Check the current and later attempts and the linked original. Only a new retry also checks failed sends."""
    predicate = f"({_COMMITTED} OR {_FAILED_SEND})" if retry else _COMMITTED
    return conn.execute(
        "SELECT 1 FROM runs r JOIN runs start ON r.topic_id=start.topic_id AND r.rowid>=start.rowid "
        f"WHERE start.run_id=? AND {predicate} LIMIT 1", (_root(conn, run),)).fetchone() is not None


def rejected_attempts(conn: sqlite3.Connection, source: str, *, creating: str = "") -> tuple[str, str]:
    """Return a refusal and the exact last attempt seen before a new Make again order."""
    rows = conn.execute(
        "SELECT n.run_id, n.status FROM runs o JOIN runs n ON n.topic_id=o.topic_id AND n.rowid>o.rowid "
        "WHERE o.run_id=? AND n.run_id<>? ORDER BY n.rowid DESC", (source, creating)).fetchall()
    latest = rows[0]["run_id"] if rows else ""
    if posting(conn, source, retry=True):
        return POSTING, latest
    if any(row["status"] not in STOPPED for row in rows):
        return "This topic has a newer version. Check Reviews or History before making another.", latest
    return "", latest


def other_commitment(conn: sqlite3.Connection, run: str, *, at_slot: bool) -> str | None:
    """Catch bookings and receipts even on failed replacements, including writes in the same clock tick."""
    # Stop at this episode's first attempt. An earlier published episode can still owe its own followers.
    # At the slot, the newer scheduled Reel keeps precedence over another scheduled Reel.
    # Only the review of the named successor shares a reservation. Receipts always count.
    reserved = None if at_slot else booked_version.reserved_source(conn, run)
    row = conn.execute(
        "SELECT r.run_id FROM runs o JOIN runs r ON r.topic_id=o.topic_id AND r.rowid<>o.rowid "
        "WHERE o.run_id=? AND r.rowid >= (SELECT rowid FROM runs WHERE run_id=?) "
        "AND NOT (? AND r.status='scheduled' AND r.rowid<o.rowid) AND ("
        "EXISTS (SELECT 1 FROM scheduled_posts p WHERE p.run_id=r.run_id "
        "AND COALESCE(p.kind,'') NOT IN ('fb_text','fb_photo') "
        "AND NOT (r.run_id IS ? AND COALESCE(p.kind,'') IN ('reel','carousel','tiktok')) "
        "AND p.status IN ('pending','waiting','blocked','posting','unknown','published')) OR "
        "EXISTS (SELECT 1 FROM publications p WHERE p.run_id=r.run_id "
        "AND COALESCE(p.channel,'') NOT IN ('upload-post:fb_text','upload-post:fb_photo') "
        "AND p.status IN ('published','unknown'))) ORDER BY r.rowid DESC LIMIT 1",
        (run, _root(conn, run), at_slot, reserved)).fetchone()
    return row["run_id"] if row else None


def resume_problem(conn: sqlite3.Connection, run: str) -> str:
    """Recheck the same decision at selection and under the write lock before resetting the worker."""
    if booked_version.discarded(conn, run):
        return booked_version.DISCARDED
    if posting(conn, run, retry=True):
        return POSTING
    try:
        _pending_source(conn, run)
    except ValueError as error:
        return str(error)
    return ""


def remember(conn: sqlite3.Connection, source: str, now: str) -> None:
    """A new request owns the next attempt. Nothing historical is reopened at install."""
    if booked_version.replacing(conn, source):
        return
    prior = _ticket(conn, source)
    if prior and prior.startswith("making:"):
        return
    # A booking can arrive after the tap, before the worker records this request.
    # Keep ownership even then. Claim and restoration both recheck the actual upload.
    if _sent_back(conn, source):
        _save(conn, source, "starting", now)


def started(conn: sqlite3.Connection, source: str, run: str, now: str, *,
            rejected_revision: int | None = None, rejected_after: str = "") -> None:
    # A retry of a failed replacement uses the original source again. Its failed sibling can
    # acquire a booking between automatic selection and creation of this new version.
    previous = conn.execute(
        "SELECT r.run_id FROM runs r JOIN runs fresh ON fresh.topic_id=r.topic_id AND fresh.rowid>r.rowid "
        "JOIN settings s ON s.key=? || r.run_id AND s.value=? "
        "WHERE fresh.run_id=? ORDER BY r.rowid LIMIT 1",
        (VERSION, source, run)).fetchone()
    if previous and posting(conn, previous[0], retry=True):
        raise ValueError(POSTING)
    ticket = _ticket(conn, source)
    rejected = conn.execute(
        "SELECT a.revision FROM runs r LEFT JOIN approvals a ON a.run_id=r.run_id AND a.topic_id=r.topic_id "
        "WHERE r.run_id=? AND r.status='rejected' AND (a.run_id IS NULL OR a.decision='rejected')",
        (source,)).fetchone()
    if rejected_revision is not None or rejected_after or rejected:
        problem, last = rejected_attempts(conn, source, creating=run)
        if problem:
            raise ValueError(problem)
        # The revision identifies the rejection. A fresh instruction also names any later stopped attempt.
        if (not rejected or _original(conn, run) != source or rejected["revision"] != rejected_revision
                or last != rejected_after or (ticket and not ticket.startswith(("restored:", "remade:")))):
            raise ValueError("That review changed. Open History and choose Make again.")
        _save(conn, source, "remade:" + run, now)
        return
    if ticket is None:
        if _sent_back(conn, source) and posting(conn, source, retry=True):
            raise ValueError(POSTING)
        return
    if ticket != "starting" or _original(conn, run) != source or not _sent_back(conn, source):
        raise ValueError("That version request changed. Open the current review.")
    if posting(conn, source, retry=True):
        raise ValueError(POSTING)
    _save(conn, source, "making:" + run, now)
    conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)", (UNDELIVERED + run, source, now))


def _window(row: sqlite3.Row) -> float:
    try:
        duration = float(row["expires_at"]) - datetime.fromisoformat(row["created_at"]).timestamp()
        if 0 < duration <= REVIEW_WINDOW_MOST:
            return duration
    except (ValueError, TypeError, OSError, OverflowError):
        pass
    return 86400.


def _reopen_panel(conn: sqlite3.Connection, run: str, revision: int) -> None:
    """As for Undo, advance the controls only on the exact previously delivered record, keeping all proofs."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_transport'").fetchone():
        return
    row = conn.execute("SELECT value FROM telegram_transport WHERE namespace='review-panel' AND key=?",
                       (run,)).fetchone()
    try:
        record = json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        return
    if (not isinstance(record, dict) or record.get("revision") != revision
            or not all(record.get(k) for k in ("files", "fingerprint", "video_hash"))):
        return
    record["revision"] = revision + 1
    conn.execute("UPDATE telegram_transport SET value=? WHERE namespace='review-panel' AND key=?",
                 (json.dumps(record), run))


def _restore(conn: sqlite3.Connection, source: str, run: str, now: str) -> bool:
    expected = ("making:" + run, "retry:" + run) if run else ("starting",)
    if _ticket(conn, source) not in expected or posting(conn, source):
        return False
    row = _sent_back(conn, source)
    if not row or not row["master_video_path"]:
        return False
    try:
        master = Path(row["master_video_path"])
        if not master.is_file() or master.is_symlink() or not master.stat().st_size:
            return False
    except (OSError, ValueError):
        return False
    newer = conn.execute(
        "SELECT 1 FROM runs r JOIN runs b ON b.run_id=? AND r.rowid>b.rowid WHERE r.topic_id=? AND "
        "r.status NOT IN ('failed','cancelled','timed_out','waiting_research')",
        (run or source, row["topic_id"])).fetchone()
    if newer:
        return False
    expires = datetime.fromisoformat(now).timestamp() + _window(row)
    conn.execute("UPDATE approvals SET decision='pending', decision_timestamp=NULL, decided_by=NULL, "
                 "telegram_message_id=NULL, revision=revision+1, created_at=?, expires_at=? WHERE run_id=?",
                 (now, expires, source))
    conn.execute("UPDATE runs SET status='pending_approval', updated_at=? WHERE run_id=?", (now, source))
    conn.execute("DELETE FROM settings WHERE key IN (?,?)",
                 (REVIEW_CLAIM_PREFIX + source, REVIEW_STALE_PREFIX + source))
    _reopen_panel(conn, source, row["revision"])
    _save(conn, source, "restored:" + run, now)
    log.info("The requested replacement did not reach review. Returned %s to review.", source)
    return True


def _earlier_request(conn: sqlite3.Connection, run: str, now: str) -> bool:
    """The last outstanding sibling ended. A previous pass may have deferred the original while it was live."""
    pair = conn.execute(
        "SELECT b.run_id, x.value AS source FROM runs d JOIN runs b ON b.topic_id=d.topic_id AND b.rowid<d.rowid "
        "JOIN settings x ON x.key=? || b.run_id JOIN settings t ON t.key=? || x.value AND t.value='retry:' || b.run_id "
        "WHERE d.run_id=? AND d.status IN ('failed','timed_out','cancelled','waiting_research') "
        "AND b.status IN ('failed','timed_out','cancelled','waiting_research') ORDER BY b.rowid DESC LIMIT 1",
        (UNDELIVERED, PREFIX, run)).fetchone()
    return bool(pair and _original(conn, pair["run_id"]) == pair["source"]
                and _restore(conn, pair["source"], pair["run_id"], now))


def stopped(conn: sqlite3.Connection, run: str, now: str) -> bool:
    if booked_version.replacing(conn, run):
        return booked_version.stopped(conn, run, now)
    source = _original(conn, run)
    if not source:
        return _earlier_request(conn, run, now)
    if _restore(conn, source, run, now):
        return True
    # A missing original cannot be reopened. Keep only this run eligible for a retry until the next request.
    conn.execute("UPDATE settings SET value=?, updated_at=? WHERE key=? AND value=?",
                 ("retry:" + run, now, PREFIX + source, "making:" + run))
    return False


def _pending_source(conn: sqlite3.Connection, run: str) -> str | None:
    """An older retry cannot resume or deliver into a later review, even before the next worker starts."""
    pending = conn.execute("SELECT value FROM settings WHERE key=?", (UNDELIVERED + run,)).fetchone()
    if not pending:
        return None
    source = pending[0]
    ticket = _ticket(conn, source)
    if _original(conn, run) != source:
        raise ValueError("The previous request changed. Open the current review.")
    if ticket == "restored:" + run:
        if not conn.execute("SELECT 1 FROM runs r JOIN approvals a ON a.run_id=r.run_id AND a.topic_id=r.topic_id "
                            "WHERE r.run_id=? AND r.status='pending_approval' AND a.decision='pending'",
                            (source,)).fetchone():
            raise ValueError("The previous review changed. Check the current video.")
    elif ticket not in ("making:" + run, "retry:" + run) or not _sent_back(conn, source):
        raise ValueError("The previous request changed. Open the current review.")
    return source


def current(conn: sqlite3.Connection, run: str) -> str | None:
    if booked_version.discarded(conn, run):
        raise ValueError(booked_version.DISCARDED)
    if booked_version.replacing(conn, run):
        # The reservation, rather than an unbooked source review, owns this delivery.
        return None
    source = _pending_source(conn, run)
    if source and (posting(conn, run) or not conn.execute(
            "SELECT 1 FROM runs WHERE run_id=? AND status IN ('producing','pending_approval','approved')",
            (run,)).fetchone()):
        raise ValueError("The previous request changed. Open the current review.")
    return source


def recording(conn: sqlite3.Connection, run: str, revision: int, now: str) -> None:
    """Make an incomplete resend visible to restart recovery until this exact revision is delivered."""
    current(conn, run)
    if booked_version.replacing(conn, run):
        # Keep the original capture marker until the first delivery. A resend has its own recovery action.
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at "
                     "WHERE settings.value LIKE 'resend:%'", (UNDELIVERED + run, f"resend:{revision}", now))
        conn.execute("UPDATE runs SET updated_at=? WHERE run_id=? AND status='pending_approval'", (now, run))


def undelivered(db: Any, run: str, revision: int) -> bool:
    """Only report a failure while this revision still needs a card."""
    if not hasattr(db, "_conn"):
        return True
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM approvals WHERE run_id=? AND revision=? AND decision='pending'",
                            (run, revision)).fetchone():
            return False
        if booked_version.replacing(conn, run):
            marker = conn.execute("SELECT value FROM settings WHERE key=?", (UNDELIVERED + run,)).fetchone()
            if not marker:
                return False  # a late callback for a revision already delivered
            if marker[0] == f"resend:{revision}":
                return True  # the open Resend action owns recovery
        stopped(conn, run, datetime.now(UTC).isoformat())
        return True


def delivered(conn: sqlite3.Connection, run: str, now: str) -> None:
    """A retry of a failed replacement may finish. Retire the restored review only with the new one."""
    source = current(conn, run)
    if booked_version.replacing(conn, run):
        conn.execute("DELETE FROM settings WHERE key=?", (UNDELIVERED + run,))
        return
    if not source:
        return
    ticket = _ticket(conn, source)
    if ticket == "restored:" + run:
        if _committed(conn, source) or not conn.execute(
                "UPDATE approvals SET decision='regenerate', decision_timestamp=?, decided_by='replacement ready', "
                "revision=revision+1 WHERE run_id=? AND decision='pending' AND EXISTS "
                "(SELECT 1 FROM runs WHERE run_id=? AND status='pending_approval')",
                (now, source, source)).rowcount:
            raise ValueError("The previous review changed. Check the current video.")
        conn.execute("UPDATE runs SET status='regenerate', updated_at=? WHERE run_id=?", (now, source))
    conn.execute("DELETE FROM settings WHERE key IN (?,?)", (PREFIX + source, UNDELIVERED + run))


def refuses_claim(conn: sqlite3.Connection, run: str, *, at_slot: bool = False) -> bool:
    """Reopening is never approval. A late receipt can arrive between review and claim."""
    if other_commitment(conn, run, at_slot=at_slot):
        return True
    if conn.execute("SELECT 1 FROM settings WHERE key=?", (REVIEW_RESET_PREFIX + run,)).fetchone():
        return True
    return _ticket(conn, run) is not None and not conn.execute(
        "SELECT 1 FROM approvals WHERE run_id=? AND decision='approved'", (run,)).fetchone()


RESTORED = "The previous video is back in Reviews. It needs a new decision."


def review_button(db: Any, run: str) -> dict[str, str] | None:
    """Only show a returned source as long as its own review is still open."""
    if not hasattr(db, "_conn"):
        return None
    try:
        with db._conn() as conn:
            row = conn.execute(
                "SELECT a.run_id FROM approvals a JOIN settings s ON s.key=? || a.run_id "
                "JOIN runs r ON r.run_id=a.run_id WHERE s.value=? AND a.decision='pending' "
                "AND r.status='pending_approval' AND NOT EXISTS (SELECT 1 FROM settings WHERE key=? || a.run_id)",
                (PREFIX, "restored:" + run, REVIEW_STALE_PREFIX)).fetchone()
            if row and posting(conn, row["run_id"]):
                return None
        if row:
            return {"text": "Open previous review", "callback_data": f"rvshow:{db.run_key(row['run_id'])}"}
    except (OSError, sqlite3.Error, AttributeError, KeyError, ValueError):
        log.warning("Could not find the earlier review for %s", run)
    return None


def interrupted(db: Any, row: sqlite3.Row, error: str, progress: str, clear: bool, *, requeue: bool = False) -> bool:
    """Compare both worker records and retire only the interrupted attempt's bookkeeping in the same write."""
    from . import worker_deadline

    run, expected = row["run_id"], row["status"]
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        seen = conn.execute("SELECT value FROM settings WHERE key='active_progress'").fetchone()
        owner = conn.execute("SELECT value FROM settings WHERE key=?",
                             (worker_deadline.OWNER_PREFIX + run,)).fetchone()
        if (seen[0] if seen else "") != progress or (owner[0] if owner else None) != row["owner"]:
            return False
        if expected == "pending_approval":
            marker = conn.execute("SELECT value FROM settings WHERE key IN (?,?)",
                                  (UNDELIVERED + run, REVIEW_RESET_PREFIX + run)).fetchone()
            if not marker:
                return False
            if (marker[0].startswith("resend:") and booked_version.replacing(conn, run)
                    and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                     "AND name='notifications'").fetchone()
                    and conn.execute("SELECT 1 FROM notifications WHERE dedupe_key IN (?,?) AND state='open'",
                                     (f"undelivered:{run}", f"review-lost:{run}")).fetchone()):
                return False  # a reported failure can still be retried from its live button
        now = datetime.now(UTC).isoformat()
        if not conn.execute("UPDATE runs SET status='failed', error=?, updated_at=? "
                            "WHERE run_id=? AND updated_at=? AND status=? AND NOT EXISTS "
                            "(SELECT 1 FROM approvals WHERE run_id=? AND "
                            "(decision NOT IN ('pending','timeout') OR "
                            "(decision='pending' AND telegram_message_id IS NOT NULL)))",
                            (error, now, run, row["updated_at"], expected, run)).rowcount:
            return False
        stopped(conn, run, now)
        if clear:
            conn.execute("DELETE FROM settings WHERE key='active_progress' AND value=?", (progress,))
        conn.execute("DELETE FROM settings WHERE key IN (?,?)",
                     (worker_deadline.STARTED_PREFIX + run, worker_deadline.NOTICE_PREFIX + run))
        # A dead worker can give back only the topic it still owns. Check this in the same write as the failure.
        queued = requeue and return_topic(conn, row["topic_id"], run, now, unclaimed=True)
    if queued:
        db._end_version_waits(row["topic_id"])
    return True


def reconcile(db: Any) -> list[str]:
    """Restore a request abandoned before a worker even created a run. Respect the existing startup grace."""
    from .control import regeneration_starting
    with db._conn() as conn:
        queued = [r["key"][len(PREFIX):] for r in conn.execute(
            "SELECT key FROM settings WHERE key GLOB ? AND value='starting'", (PREFIX + "*",))]
    opened = []
    for source in queued:
        state = db.get_run(source)
        if not state or regeneration_starting(db, state):
            continue
        with db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # A new request or a worker may have won the race since the first read.
            from .control import REGEN_STARTING_PREFIX, REGEN_STARTING_SECONDS
            now = datetime.now(UTC)
            if not conn.execute("SELECT 1 FROM runs WHERE run_id=? AND updated_at=? AND NOT EXISTS "
                                "(SELECT 1 FROM settings WHERE key=? AND CAST(value AS REAL)>?)",
                                (source, state.get("updated_at"), REGEN_STARTING_PREFIX + source,
                                 now.timestamp() - REGEN_STARTING_SECONDS)).fetchone():
                continue
            if _restore(conn, source, "", now.isoformat()):
                opened.append(source)
    return opened
