"""The run deadline (QF-74).

A run's production is bounded by RUN_DEADLINE_MINUTES, counted from when its process claims it (claim_run) and
never while a human decision is awaited. Two layers:

  1. In the worker, at every stage boundary (PipelineCoordinator._check_cancel): past the deadline, a run that is
     still being made stops as timed_out, keeps its files (a re-render continues from them), its topic goes back in
     the queue, its progress card says why, and one Needs-you notice is sent.
  2. In the supervisor that launched the worker (run_in_worker, the bot's monitor): a worker whose production time
     passes the deadline plus RUN_DEADLINE_GRACE_MINUTES without stopping itself (a stage that never reaches a
     boundary) has its own process tree stopped; then its producing run is marked timed_out the same way and an
     upload it interrupted is held as publish_unknown for reconciliation, never retried.

Only the supervisor's own child is ever stopped, identified by its process handle; the runs it may change are the
ones that child claimed under the random attempt id the supervisor gave it (RELIC_WORKER_ATTEMPT).
"""
import html
import json
import logging
import os
import signal
import subprocess
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from . import config
from .operator_jobs import JobCancelled

log = logging.getLogger(__name__)

OWNER_PREFIX = "run_owner:"  # main.RUN_OWNER_PREFIX
STARTED_PREFIX = "run_started:"  # when this run's production last started (claim_run)
NOTICE_PREFIX = "run_deadline_notice:"
WAITING = frozenset({"pending_approval", "timeout"})  # a human decision is awaited: no production time counts

_started: dict[str, float] = {}
_stopped: set[str] = set()  # runs this process stopped at their deadline: every later boundary stops them again
_lock = threading.Lock()


class RunDeadlineExceeded(JobCancelled):
    """A run's production passed its deadline; raised at a stage boundary like an operator's cancel."""


# ------------------------------------------------------------ in the worker
def mark_started(run_id: str) -> None:
    """Starts the run's production clock in this process (each claim, so a resume starts a new one, and a run
    stopped earlier in this process and claimed again is no longer stopped)."""
    with _lock:
        _started[run_id] = monotonic()
        _stopped.discard(run_id)


def production_seconds(run_id: str) -> float | None:
    with _lock:
        started = _started.get(run_id)
    return None if started is None else monotonic() - started


def overdue(run_id: str) -> bool:
    elapsed = production_seconds(run_id)
    return elapsed is not None and elapsed > config.RUN_DEADLINE_MINUTES * 60


def mark_stopped(run_id: str) -> None:
    with _lock:
        _stopped.add(run_id)


def stopped_here(run_id: str) -> bool:
    """Whether this process stopped the run at its deadline (so a stage that swallowed the stop meets it again)."""
    with _lock:
        return run_id in _stopped


def requeue_topic(db, run: dict[str, Any]) -> bool:
    """Puts a timed-out run's topic back in the queue, only while that run is what holds it in production: in a dual
    run the Reel may already be scheduled or posted when its documentary stops, and that topic stays as it is."""
    if not run.get("topic_id"):
        return False
    from . import version_review
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return version_review.return_topic(conn, run["topic_id"], run["run_id"], datetime.now(UTC).isoformat())


def forget(db, run_id: str, keep_start: bool = False) -> None:
    """Drops a run's deadline bookkeeping once the run has ended: its notice key, and its production start unless
    `keep_start` (its review is still undecided: the booking that follows reads the start, missed_slot_notice)."""
    keys = (NOTICE_PREFIX + run_id,) if keep_start else (NOTICE_PREFIX + run_id, STARTED_PREFIX + run_id)
    with db._conn() as conn:
        conn.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(keys))})", keys)


def release(db, run_id: str) -> None:
    """At release_run: the start is kept while the run waits for your decision, and dropped otherwise."""
    run = db.get_run(run_id) or {}
    forget(db, run_id, keep_start=run.get("status") in WAITING)


def kept_line(run_id: str, run: dict[str, Any], db: Any = None) -> str:
    from . import booked_version, version_review
    if db is not None and (booking := booked_version.recovery(db, run_id)):
        return booking[0]
    if db is not None and version_review.review_button(db, run_id):
        return version_review.RESTORED
    from .resume_points import kept_phrase, worth_resuming
    run_dir = config.OUTPUT_DIR / run_id
    try:
        if worth_resuming(run_dir, run):
            return f"Its files are kept: Re-render continues from {kept_phrase(run_dir, run) or 'what it made'}."
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.debug("Could not tell what %s keeps: %s", run_id, e)
    return "It stopped before its script passed the fact check, so the topic is simply made again."


def notice_once(db, run_id: str, text: str, notify: Callable[..., Any]) -> bool:
    """The one Needs-you notice for a run stopped at its deadline, whichever process stops it first."""
    key = NOTICE_PREFIX + run_id
    if db.get_setting(key):
        return False
    db.set_setting(key, datetime.now(UTC).isoformat())
    _say_deadline(db, run_id, text, notify)
    return True


def _say_deadline(db, run_id: str, text: str, notify: Callable[..., Any]) -> None:
    # The clean chat: the run's one failure item, with its actions (UI-01, design §10.2).
    from . import notifications
    notifications.say(notify, text, group="needs", key=f"fail:{run_id}", run=run_id,
                      actions=notifications.failure_actions(db, run_id))


def stop_reason(minutes: float) -> str:
    return f"Passed its {minutes:g}-minute production deadline"


def deadline_notice(label: str, minutes: float, kept: str, grace: float | None = None, publishing: bool = False,
                    requeued: bool = True) -> str:
    """The Needs-you notice. `minutes` is the deadline; `grace` is given when the supervisor stopped the worker
    (no stage boundary was reached in the grace minutes after the deadline)."""
    if grace is None:
        how = f"took longer than {minutes:g} minutes and was stopped"
    else:
        how = f"took longer than {minutes:g} minutes, went on for {grace:g} more, and was stopped"
    if publishing:
        return (f"⏱ <b>Run stopped at its deadline</b>\n\n<b>{html.escape(label)}</b> {how} while it was being sent. "
                "It may be live: look at the platform, then answer It posted or It didn't post below. "
                "Nothing is sent again until then.")
    topic = (" The topic is back in the queue." if requeued else
             " Its topic is left as it is: this run was not what held it in production.")
    return (f"⏱ <b>Run stopped at its deadline</b>\n\n<b>{html.escape(label)}</b> {how}. Nothing was posted. "
            f"{kept}{topic}")


# ------------------------------------------------------------ in the supervisor
def owned_runs(db, attempt: str) -> list[dict[str, Any]]:
    """The runs the worker started under `attempt` has claimed (released claims are cleared and not listed)."""
    if db is None or not attempt:
        return []
    with db._conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (OWNER_PREFIX + "%",)).fetchall()
    runs = []
    for row in rows:
        try:
            owner = json.loads(row["value"] or "{}")
        except ValueError:
            continue
        if isinstance(owner, dict) and owner.get("attempt") == attempt:
            run = db.get_run(row["key"][len(OWNER_PREFIX):])
            if run:
                runs.append(run)
    return runs


def launch_options() -> dict[str, Any]:
    """A worker in its own session on POSIX, so stopping its group never reaches the daemon's."""
    return {} if os.name == "nt" else {"start_new_session": True}


def stop_worker_tree(proc) -> None:
    """Stops this supervisor's own child and every process it started, then reaps the child."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        result = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30, check=False)
        if result.returncode and proc.poll() is None:
            raise RuntimeError("Could not stop the timed-out worker's process tree")
    else:
        os.killpg(proc.pid, signal.SIGKILL)  # its own session (launch_options), never the daemon's group
    proc.wait(timeout=30)


def supervise(proc, limit: float, db, attempt: str) -> tuple[Any, Any, bool]:
    """Waits for the worker like communicate(), and stops it once its production time passes `limit` seconds.
    Production time stops while every run it claimed waits for a human decision, and starts again from zero
    after one (what follows a decision is new work: a regeneration, a re-cut or the upload).
    Returns (stdout, stderr, stopped). `db` None: this process's database, opened once the worker outlives a poll."""
    if not 0 < limit < float("inf"):
        raise ValueError("The worker's limit must be a positive number of seconds")
    elapsed, waiting = 0.0, False
    while True:
        tick = config.WORKER_POLL_SECONDS if waiting else max(0.001, min(config.WORKER_POLL_SECONDS, limit - elapsed))
        started = monotonic()
        try:
            stdout, stderr = proc.communicate(timeout=tick)
            return stdout, stderr, False
        except subprocess.TimeoutExpired:
            pass
        if not waiting:
            elapsed += monotonic() - started
        try:
            if db is None:  # opened here, so a failed open is retried at the next poll
                from .db import PipelineDatabase
                db = PipelineDatabase()
            runs = owned_runs(db, attempt)
            now_waiting = bool(runs) and all(r["status"] in WAITING for r in runs)
        except Exception as e:  # noqa: BLE001 - any failure to read is an unknown state, never a reason to stop
            # Unknown state: a worker is never stopped on a guess. Counting carries on as it was, and the stop waits
            # for a poll that can read the runs (a review may have begun meanwhile).
            log.warning("Could not read the worker's runs (%s); it is not stopped on an unknown state.", e)
            continue
        if waiting and not now_waiting:
            elapsed = 0.0  # a decision was made: what follows is new work with its own deadline
        waiting = now_waiting
        if not waiting and elapsed >= limit:
            log.error("Worker PID %s passed its %.0f-minute limit without stopping; stopping its process tree.",
                      proc.pid, limit / 60)
            stop_worker_tree(proc)
            stdout, stderr = proc.communicate(timeout=30)
            return stdout, stderr, True


def _record(conn, key: str) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    try:
        value = json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def claim(db, run_id: str, identity: str | None, now: str) -> None:
    """Do not inherit another worker's progress record, clock or already-sent notice on the same run."""
    owner = {"pid": os.getpid(), "identity": identity, "attempt": config.WORKER_ATTEMPT_ID}
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = _record(conn, OWNER_PREFIX + run_id)
        if any(previous.get(k) != v for k, v in owner.items()):
            if _record(conn, "active_progress").get("run_id") == run_id:
                conn.execute("DELETE FROM settings WHERE key='active_progress'")
            conn.execute("DELETE FROM settings WHERE key=?", (NOTICE_PREFIX + run_id,))
        conn.executemany("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                         [(OWNER_PREFIX + run_id, json.dumps({**owner, "at": now}), now),
                          (STARTED_PREFIX + run_id, now, now)])


def release_owned(db, run_id: str) -> None:
    """A late release must not clear the claim or deadline of a successor."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        owner = _record(conn, OWNER_PREFIX + run_id)
        if owner.get("pid") != os.getpid() or owner.get("attempt", "") != config.WORKER_ATTEMPT_ID:
            return
        conn.execute("DELETE FROM settings WHERE key IN (?,?)", (OWNER_PREFIX + run_id, NOTICE_PREFIX + run_id))
        row = conn.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not row or row[0] not in WAITING:
            conn.execute("DELETE FROM settings WHERE key=?", (STARTED_PREFIX + run_id,))


def _stop_if_owned(db, run: dict[str, Any], attempt: str, minutes: float) -> tuple[dict, bool, bool] | None:
    """Retire one attempt, its progress and its deadline in the same write that checks the worker."""
    from . import version_review

    run_id, old = run["run_id"], run["status"]
    new = "timed_out" if old == "producing" else "publish_unknown"
    error = (stop_reason(minutes) + " and was stopped by its supervisor." if old == "producing" else
             "Stopped during its upload by the run deadline; reconcile the platform before retrying.")
    now = datetime.now(UTC).isoformat()
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")

        owner = _record(conn, OWNER_PREFIX + run_id)
        if not attempt or owner.get("attempt") != attempt:
            return None
        progress = _record(conn, "active_progress")
        if progress.get("run_id") != run_id:
            progress = {}
        elif (progress.get("owner_pid") and owner.get("pid") != progress.get("owner_pid")
              or progress.get("owner_identity") and owner.get("identity") != progress.get("owner_identity")):
            return None
        if not conn.execute("UPDATE runs SET status=?, error=?, updated_at=? WHERE run_id=? AND status=? "
                            "AND updated_at=?", (new, error, now, run_id, old, run["updated_at"])).rowcount:
            return None
        requeued = False
        if new == "timed_out":
            version_review.stopped(conn, run_id, now)
            requeued = version_review.return_topic(conn, run["topic_id"], run_id, now)
        else:
            conn.execute("UPDATE topics SET status='publish_unknown', last_run_id=?, updated_at=? WHERE id=? "
                         "AND (last_run_id=? OR last_run_id IS NULL)", (run_id, now, run["topic_id"], run_id))
        if progress:
            conn.execute("DELETE FROM settings WHERE key='active_progress'")
        said = conn.execute("DELETE FROM settings WHERE key=?", (NOTICE_PREFIX + run_id,)).rowcount
        conn.execute("DELETE FROM settings WHERE key=?", (STARTED_PREFIX + run_id,))
        return progress, requeued, not said


def finalize_stopped_worker(db, attempt: str, notify: Callable[..., Any], minutes: float, grace: float,
                            finish_card: Callable[..., Any] | None = None) -> list[str]:
    """Only the attempt stopped by the supervisor can lose its run, progress, topic or deadline."""
    from .publication_lock import exclusive
    from .stage_timer import file_findings

    changed: list[str] = []
    for run in owned_runs(db, attempt):
        run_id, old = run["run_id"], run["status"]
        if old not in ("producing", "publishing"):
            continue
        with exclusive(db.db_path, "topic-images:" + str(run["topic_id"])) as acquired:
            # The supervisor may get only this one call. Its transaction checks the attempt and owns all
            # cleanup. Only finishing a card or writing files needs to exclude a concurrent retry.
            stopped = _stop_if_owned(db, run, attempt, minutes)
            if stopped is None:
                continue
            progress, requeued, first = stopped
            if old == "publishing":
                db._end_version_waits(run["topic_id"])
            if acquired and finish_card and progress.get("message_id"):
                try:
                    finish_card(progress["message_id"], progress.get("topic_title") or run_id, run_id,
                                success=False, error=stop_reason(minutes))
                except (OSError, RuntimeError, ValueError, TypeError) as e:
                    log.debug("Could not finish the progress card of %s: %s", run_id, e)
            if acquired:
                file_findings(db, run_id, config.OUTPUT_DIR / run_id)
            if first:
                label = db.run_label(run_id) if hasattr(db, "run_label") else run_id
                text = deadline_notice(label, minutes, kept_line(run_id, run, db), grace=grace,
                                       publishing=old == "publishing", requeued=requeued)
                _say_deadline(db, run_id, text, notify)
            log.warning("Run %s was stopped at its deadline while %s.", run_id, old)
            changed.append(run_id)
    return changed


# ------------------------------------------------------------ the slot a late run missed
def missed_slot_notice(db, run: dict[str, Any], booked, now: datetime, taken_days, notify: Callable[..., Any]) -> bool:
    """Says so when an approved Reel is booked later than the slot it was made for: the slot the booking rule
    (topic_policy.next_safe_slot: its anniversary day, the sensitive-topic spacing) gives from when its production
    started (run_started, else the run's creation). A Reel booked on its anniversary, or pushed by the spacing, did
    not miss anything. Never moves anything; True when it said so."""
    from . import post_schedule
    from .topic_policy import SensitiveSpacingError, next_safe_slot
    try:  # a notice never fails the booking it describes
        raw = db.get_setting(STARTED_PREFIX + run["run_id"]) or run.get("created_at")
        started = datetime.fromisoformat(str(raw))
        started = started if started.tzinfo else started.replace(tzinfo=UTC)
        try:   # a store without the topic rules (no topic_problem) has only the plain next free slot
            intended = (next_safe_slot(db, run.get("topic_id") or "", started, set(taken_days), run_id=run["run_id"])
                        if hasattr(db, "topic_problem") else post_schedule.next_reel_slot(started, taken_days))
        except SensitiveSpacingError:   # no safe day could be told from its start: no claim that it missed one
            return False
        if booked <= intended:
            return False
        today = intended.astimezone(post_schedule.tz()).date() == now.astimezone(post_schedule.tz()).date()
        label = db.run_label(run["run_id"])
    except (TypeError, ValueError, KeyError, AttributeError) as e:
        log.warning("Could not tell whether %s missed its slot: %s", run.get("run_id"), e)
        return False
    heading = "Missed today's slot" if today else "Missed its first slot"
    # Needs you, as _reschedule's missed-slot notice (QF-71: the two had drifted, this one went out as "studio"):
    # the caller's notify is the coordinator's _notice(section="needs") with the run's key and the episode's action
    notify(f"⏰ <b>{heading}</b> ({html.escape(post_schedule.fmt(intended))}): {html.escape(label)} was approved "
           f"too late for it, so it is booked for {html.escape(post_schedule.fmt(booked))}.")
    return True
