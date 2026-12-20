"""Cooperative operator jobs. Cancellation never claims a remote request was refunded."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta, timezone
import json
import os
import threading
from uuid import uuid4

_CANCEL = ContextVar("operator_cancel", default=None)


# Jobs whose resource names a run (<prefix>:<run key>[:<page>]): their work runs under that run, so its spend is booked
# to the run, and it is the job's spend (U-09 round 2: a Carousel preview's scene plan, from its review card or panel).
RUN_RESOURCES = {"ccar", "rvx"}


class JobCancelled(Exception):
    pass


# rc85 (dev, 2026-12-20): a job record from 2026-10-22 stayed "running" after its process died; its PID was later
# reused by a process whose identity could not be read ("unknown"), so the record counted as live and
# windows_runtime.ps1 -Action Stop refused. A process whose identity cannot be read is still taken as the owner
# (it may be: the guard stays cautious), but only for a record written since this machine last started and within
# UNKNOWN_OWNER_MAX_AGE: no operator job lasts that long (a run stops at RUN_DEADLINE_MINUTES plus its grace, 4 h by
# default), and no process survives a restart.
UNKNOWN_OWNER_MAX_AGE = timedelta(hours=24)


def boot_time() -> datetime | None:
    """When this machine last started (UTC), or None when it cannot be read. On Windows the tick count includes
    sleep and hibernation, and a fast-startup boot may keep counting: then the time is earlier than the real start,
    which only makes a record look newer (the guard stays cautious)."""
    try:
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32")
            kernel.GetTickCount64.restype = ctypes.c_ulonglong
            return datetime.now(UTC) - timedelta(milliseconds=int(kernel.GetTickCount64()))
        from pathlib import Path
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return datetime.fromtimestamp(int(line.split()[1]), UTC)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _written(job) -> datetime | None:
    """The latest time the job's record was written (updated_at, running_at), or None."""
    stamps = []
    for key in ("updated_at", "running_at"):
        try:
            stamp = datetime.fromisoformat(str(job.get(key)))
        except (TypeError, ValueError):
            continue
        stamps.append(stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC))
    return max(stamps) if stamps else None


def owner_state(job, now: datetime | None = None) -> str:
    """Whether the process that ran an unfinished job is still running it: "live" (its PID's process has the
    recorded identity), "unverified" (a process holds the PID and its identity cannot be read, and the record is
    recent: it may be the owner), or "gone" (no process, another process, or an unreadable one holding the PID of a
    record written before this machine last started or more than UNKNOWN_OWNER_MAX_AGE ago)."""
    from .process_state import identity
    observed = identity(job.get("owner_pid", 0))
    if observed is None:
        return "gone"
    if observed != "unknown":
        return "live" if observed == job.get("owner_identity") else "gone"
    written = _written(job)
    if written is None:
        return "unverified"
    now = now or datetime.now(UTC)
    boot = boot_time()
    if (boot is not None and written < boot) or now - written > UNKNOWN_OWNER_MAX_AGE:
        return "gone"
    return "unverified"


def live_job_count(connection):
    """Read-only reload guard; ambiguous process access must also block stopping (owner_state "unverified"), unless
    the record predates this machine's start or is older than UNKNOWN_OWNER_MAX_AGE."""
    count = 0
    for row in connection.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%'"):
        job = json.loads(row[0])
        if job["state"] in {"queued", "running", "cancelling"} and owner_state(job) != "gone":
            count += 1
    return count


def checkpoint():
    event = _CANCEL.get()
    if event is not None and event.is_set():
        raise JobCancelled("Cancelled by operator")


@contextmanager
def cancellable(event):
    token = _CANCEL.set(event)
    try:
        checkpoint()
        yield
        checkpoint()
    finally:
        _CANCEL.reset(token)


NOT_STARTED = "not_started"   # a run that never started: a terminal state, listed in Jobs with its reason
ENDED_STATES = ("completed", "cancelled", "failed", NOT_STARTED)


def record_not_started(db, title: str, reason: str) -> str:
    """Lists in Jobs a run that never started (refused before its run row was made: its photo set not ready, the
    pre-flight failed, nothing ready in the queue), with its reason. Such a run left no run row and no Jobs entry,
    only a notification (production 2026-12-17 18:06Z). A record only: nothing selects, retries or books from it.
    The same run refused again for the same reason, with nothing recorded in Jobs since, updates that record: its
    count and its latest time (review round 2, N5: a week paused filled Recent with one line a day). Returns the
    record's id."""
    from .telegram_bot import _MASKER   # masked as a failed job's detail is (review L3: pre-flight lines go here)
    detail = _MASKER.mask(" ".join(str(reason).split()))[:400]
    with db._conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%' "
                           "ORDER BY updated_at DESC LIMIT 1").fetchone()
    try:
        last = json.loads(row[0]) if row else None
    except (ValueError, TypeError):
        last = None
    if (isinstance(last, dict) and last.get("state") == NOT_STARTED and last.get("title") == title
            and last.get("error_detail") == detail and last.get("id")):
        job = {**last, "count": int(last.get("count") or 1) + 1}
    else:
        job = {"id": uuid4().hex[:12], "title": title, "resource": "", "state": NOT_STARTED,
               "error_detail": detail, "owner_pid": os.getpid()}
    Jobs(db)._save(job)
    return job["id"]


class Jobs:
    def __init__(self, db):
        self.db = db
        self.active = {}
        self.lock = threading.RLock()
        self.slots = 2   # the executor's workers (telegram_bot._background), read again at each submit

    def _save(self, job):
        job["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.db.set_setting("operator_job:" + job["id"], json.dumps(job))
        with self.db._conn() as conn:
            marks = ",".join("?" * len(ENDED_STATES))
            conn.execute(f"""DELETE FROM settings WHERE key IN (
                SELECT key FROM settings WHERE key LIKE 'operator_job:%'
                AND json_valid(value) AND json_extract(value,'$.state') IN ({marks})
                ORDER BY updated_at DESC LIMIT -1 OFFSET 200)""", ENDED_STATES)

    def ahead(self, job_id):
        """How many jobs this one waits behind: those submitted before it that have not ended (running or queued)
        while they fill every worker slot; 0 when it can start now. `self.active` keeps submission order."""
        with self.lock:
            earlier = []
            for key in self.active:
                if key == job_id:
                    break
                earlier.append(key)
            return len(earlier) if len(earlier) >= self.slots else 0

    def submit(self, executor, title, work, complete, resource="", announce=None, waiting=None):
        """`announce(job)` draws its screen when it starts; `waiting(job, n)`, when every worker is busy, says it
        waits behind n job(s) until then (the screen said only "Working…": batch 2026-12-09)."""
        from .process_state import identity
        self.slots = getattr(executor, "_max_workers", self.slots)
        with self.lock:
            if len(self.active) >= 12:
                raise ValueError("The job queue is full; wait for a job or cancel one in /jobs")
            if resource and any(j[0]["resource"] == resource for j in self.active.values()):
                raise ValueError("A job for this item is already running; open /jobs")
            job = {"id": uuid4().hex[:12], "title": title, "resource": resource,
                   "state": "queued", "owner_pid": os.getpid(), "owner_identity": identity(os.getpid())}
            event = threading.Event()
            self.active[job["id"]] = (job, event)
            self._save(job)
        drawn = threading.Lock()   # the waiting line never lands over the screen its start drew

        def run():
            result = None
            try:
                with cancellable(event):
                    with drawn:
                        with self.lock:
                            job["state"] = "running"
                            job["running_at"] = datetime.now(UTC).isoformat()   # what a cancel would lose
                            self._save(job)
                        if announce:
                            announce(job)
                    result = work()
                state = "completed"
            except JobCancelled:
                state = "cancelled"
            except Exception as exc:
                state = "failed"
                job["error_type"] = type(exc).__name__
                from .telegram_bot import _MASKER
                job["error_detail"] = _MASKER.mask(str(exc))[:400]
            with self.lock:
                job["state"] = "cancelled" if state == "completed" and event.is_set() else state
                self._save(job)
            try:
                delivered = complete(job, result)
                job["delivery"] = "suppressed_or_unconfirmed" if delivered is False else "attempted"
            except Exception as exc:
                from .telegram_bot import _MASKER
                job["delivery"] = "failed"
                job["delivery_error"] = _MASKER.mask(str(exc))[:300]
            with self.lock:
                self._save(job)
                self.active.pop(job["id"], None)

        try:
            executor.submit(run)
        except Exception:
            with self.lock:
                self.active.pop(job["id"], None)
                job["state"] = "failed"
                self._save(job)
            raise
        if waiting:
            with drawn:
                behind = self.ahead(job["id"]) if job["state"] == "queued" else 0
                if behind:
                    waiting(job, behind)
        return job["id"]

    def cancel(self, key):
        with self.lock:
            if key not in self.active:
                return False
            job, event = self.active[key]
            event.set()
            job["state"] = "cancelling"
            self._save(job)
            return True

    def stakes(self, key):
        """What cancelling a job of this process would throw away (U-09): {"title", "state", "elapsed" (seconds it has
        been running; 0 while queued), "spent" (USD of AI and media spend recorded since it started: outside any run,
        or in the run its resource names, RUN_RESOURCES)}. None when the job is not running here (finished, or another
        process's). Spend is not tagged with its job, so other work running at the same time can add to it: it is a
        figure for "is anything paid at stake", and the question says so."""
        with self.lock:
            entry = self.active.get(key)
            if entry is None:
                return None
            job = dict(entry[0])
        out = {"title": job.get("title", ""), "state": job.get("state", ""), "elapsed": 0.0, "spent": 0.0}
        started = job.get("running_at")
        if started:
            out["elapsed"] = max(0.0, (datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds())
            out["spent"] = self.db.spend_since(started, self.run_of(job.get("resource", "")))
        return out

    def run_of(self, resource):
        """The run a job's resource names (its spend is booked to that run), or None."""
        prefix, _, ref = (resource or "").partition(":")
        ref = ref.partition(":")[0]
        if prefix not in RUN_RESOURCES or not ref:
            return None
        run_id = self.db.resolve_run(ref)
        return run_id if self.db.get_run(run_id) else None

    def recorded_state(self, key):
        """A job's state as its record says, read as /jobs reads it: completed, failed or cancelled when it ended;
        interrupted when the process that ran it is gone (a restart); unverified when another live process owns it;
        None when there is no record of it."""
        try:
            job = json.loads(self.db.get_setting("operator_job:" + str(key)) or "null")
        except (ValueError, TypeError):
            return None
        if not isinstance(job, dict) or "state" not in job:
            return None
        return self._effective(job)["state"]

    def _effective(self, job):
        if job["state"] in {"queued", "running", "cancelling"} and job.get("id") not in self.active:
            job["state"] = "interrupted" if owner_state(job) == "gone" else "unverified"
        return job

    def recent(self):
        with self.db._conn() as conn:
            rows = conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%' ORDER BY updated_at DESC LIMIT 100").fetchall()
        jobs = []
        for row in rows:
            try:
                job = json.loads(row[0])
                if isinstance(job, dict) and all(k in job for k in ("state","id","updated_at")):
                    jobs.append(job)
            except (ValueError, TypeError):
                continue
        for job in jobs:
            self._effective(job)
        return sorted(jobs, key=lambda j: j["updated_at"], reverse=True)[:8]
