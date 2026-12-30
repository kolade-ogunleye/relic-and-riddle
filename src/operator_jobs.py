"""Cooperative operator jobs. Cancellation never claims a remote request was refunded."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta, timezone
import json
import logging
import os
import threading
from typing import NamedTuple
from uuid import uuid4

from . import job_names

log = logging.getLogger(__name__)
_CANCEL = ContextVar("operator_cancel", default=None)
_CURRENT_ID = ContextVar("operator_job_id", default="")


def current_id() -> str:
    """The durable job record to which a saved result belongs, or an empty string outside Jobs."""
    return _CURRENT_ID.get()


class SavedResult(NamedTuple):
    """The work has committed. Even a late Cancel must deliver its result and recovery actions."""
    text: str
    buttons: list[list[dict[str, str]]]


# Jobs whose resource names a run (<prefix>:<run key>[:<page>]): their work runs under that run, so its spend is booked
# to the run, and it is the job's spend (U-09 round 2: a Carousel preview's scene plan, from its review card or panel).
RUN_RESOURCES = {"ccar", "rvx"}


class JobCancelled(Exception):
    pass


NOT_SAID = "Something went wrong inside the bot. Its log has the details."
# Folders of the checkout whose files are installed packages, never this program's own code (refusal_of)
INSTALLED_PARTS = frozenset({"site-packages", "dist-packages", ".venv", "venv"})
NO_NETWORK = "A network request did not go through. Try again in a while."


class Refusal(RuntimeError):
    """rc86 fix round 1, A9: a sentence written for the operator, raised where a ValueError does not fit (a report
    that could not be given a number, an empty queue, no research provider configured). The one type the job and
    command layer shows by type (refusal_of), whichever file raises it: A9 showed only ValueErrors, so these
    sentences, shown by the release before it, became "Something went wrong inside the bot". Raise it only with
    words written for the operator, never with a library's or Python's own message: its text is shown as it is.
    A RuntimeError, as these sites raised before, so every `except RuntimeError` still catches them.
    `temporary`: whether time alone changes the answer (a provider overloaded, a quota that resets, the fact re-check
    waiting). Decided by each class that raises it, never from its words: a temporary refusal is offered Try again
    with its sentence, one that needs the operator (a key, credit, a budget or limit) is not (rc86 fix round 3)."""

    temporary = False


class RefusalWithAction(Refusal):
    """A saved change needs a specific recovery button on the current job's result screen."""

    def __init__(self, message: str, text: str, callback: str):
        super().__init__(message)
        self.button = {"text": text, "callback_data": callback}


class NotNow(Refusal, ValueError):
    """rc97: nothing is wrong with what was asked: a service is busy or holds us off, or a run holds the topic. Time
    alone mends it, so it is offered Try again and what was typed for it does not stay in the chat. Still a ValueError,
    as these sites raised before."""

    temporary = True


def refusal_of(error: BaseException) -> str:
    """rc86 A9: the sentence a handler refused with, written for the operator: a Refusal's message, or the message
    of a ValueError raised by a `raise` statement of this program's own code ("Unknown topic number"). "" for
    anything else: Python's own errors (a bad unpack, int("x")), a library's, a decode error. Their text is for the
    log, never for a screen."""
    if isinstance(error, Refusal):
        return str(error).strip()
    if not isinstance(error, ValueError) or isinstance(error, UnicodeError):
        return ""
    import traceback
    from pathlib import Path
    frames = traceback.extract_tb(error.__traceback__)
    if not frames:
        return ""
    try:   # this program's own code: the checkout this module is in (main.py, src, scripts)
        # its path below the checkout (a ValueError when it is not under it)
        below = Path(frames[-1].filename).resolve().relative_to(Path(__file__).resolve().parents[1]).parts
        # fix round 1, R6: never an installed package. Development and production keep `.venv` inside the checkout,
        # so "under the checkout" took requests' and PIL's ValueErrors for this program's own sentences ("Invalid
        # URL 'api.example.org/bot<token>/getFile': No scheme supplied" was shown to the operator). Fix round 2, F3:
        # the names are looked for below the checkout only: a checkout kept under a folder named venv or
        # site-packages lost every sentence of its own
        own = not ({part.lower() for part in below} & INSTALLED_PARTS)
    except (OSError, ValueError):
        own = False
    words = str(error).strip()
    return words if own and "raise" in (frames[-1].line or "").split() else ""


def final_refusal(error: BaseException) -> str:
    """rc86 fix round 3: refusal_of's sentence when asking again cannot change the answer, so no Try again is offered
    with it; "" for a temporary refusal (Refusal.temporary: it is shown as a failure, with its sentence and Try again)
    and for anything that is no refusal."""
    return "" if isinstance(error, Refusal) and error.temporary else refusal_of(error)


def _raised_at(error: BaseException, frames: int = 4) -> str:
    """Where an error was raised, for the log: the innermost frames as file:line in function, outermost first. No
    source text and no values, so nothing a secret could be in."""
    import traceback
    from pathlib import Path
    found = traceback.extract_tb(error.__traceback__)[-frames:]
    return " > ".join(f"{Path(f.filename).name}:{f.lineno} in {f.name}" for f in found) or "an unknown place"


def failure_words(error: BaseException) -> str:
    """rc86 A9: what a failure says to the operator: a refusal's own sentence, else what kind of failure it was in
    plain words. Never Python's exception text, the address of a failed request or a host's name."""
    import requests
    return refusal_of(error) or (
        NO_NETWORK if isinstance(error, (requests.RequestException, ConnectionError, TimeoutError)) else NOT_SAID)


def said(job: dict) -> str:
    """What a failed job's record says to the operator (failure_words, kept at the failure); a record written by an
    earlier release holds only the exception's text, which is not shown."""
    return job.get("said") or (NOT_SAID if job.get("error_detail") else "")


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


def cancel_asked() -> bool:
    """Whether the job this work runs in was asked to stop, for work that has to end a step first (checkpoint raises
    at once)."""
    event = _CANCEL.get()
    return event is not None and event.is_set()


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
        self.pools = {}   # {job id: (its executor, that one's workers)} of the active ones (rc103: pages have theirs)

    def _save(self, job):
        job["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.db.set_setting("operator_job:" + job["id"], json.dumps(job))
        with self.db._conn() as conn:
            marks = ",".join("?" * len(ENDED_STATES))
            conn.execute(f"""DELETE FROM settings WHERE key IN (
                SELECT key FROM settings WHERE key LIKE 'operator_job:%'
                AND json_valid(value) AND json_extract(value,'$.state') IN ({marks})
                ORDER BY updated_at DESC LIMIT -1 OFFSET 200)
                AND NOT (json_extract(value,'$.state') = ? AND updated_at >= ?)""",   # why a day had no video (today)
                         (*ENDED_STATES, NOT_STARTED, (datetime.now(UTC) - timedelta(days=3)).isoformat()))

    def _kept(self, job) -> None:
        """_save of a job that runs: a database that cannot be written now never ends its work, nor keeps it "running"
        until the bot restarts (rc103)."""
        try:
            self._save(job)
        except Exception as e:  # noqa: BLE001 - as said above
            log.warning("The record of job %s was not written: %s", job.get("id"), e)

    def ahead(self, job_id):
        """How many jobs this one waits behind: those submitted before it to the same workers that have not ended
        (running or queued) while they fill every one of them; 0 when it can start now. `self.active` keeps submission
        order."""
        with self.lock:
            mine, workers = self.pools.get(job_id, (None, self.slots))
            earlier = []
            for key in self.active:
                if key == job_id:
                    break
                if self.pools.get(key, (None,))[0] == mine:
                    earlier.append(key)
            return len(earlier) if len(earlier) >= workers else 0

    def submit(self, executor, title, work, complete, resource="", announce=None, waiting=None, typed=None,
               subject=None):
        """`subject`: whom the job is about when its resource does not say it (job_names). `typed`: the
        command that asked for it, kept until the job ends (cut_off).
        `announce(job)` draws its screen when it starts; `waiting(job, n)`, when every worker is busy, says it waits
        behind n job(s) until then (the screen said only "Working…": batch 2026-12-09)."""
        from .process_state import identity
        self.slots = getattr(executor, "_max_workers", self.slots)
        with self.lock:
            if sum(self.pools.get(k, (id(executor),))[0] == id(executor) for k in self.active) >= 12:
                raise NotNow("The job queue is full; wait for a job or cancel one in /jobs")
            whole, short = (subject, subject) if subject else job_names.subject(self.db, resource)
            if resource and any(j[0]["resource"] == resource for j in self.active.values()):
                raise NotNow((f"{title} for {short}" if short else "A job for this item")
                             + " is already running; open /jobs")
            job = {"id": uuid4().hex[:12], "title": title, "resource": resource,
                   "state": "queued", "owner_pid": os.getpid(), "owner_identity": identity(os.getpid())}
            if whole:
                job.update(subject=whole, short=short)
            if typed:
                job["typed"] = typed
            event = threading.Event()
            self.active[job["id"]] = (job, event)
            self.pools[job["id"]] = (id(executor), self.slots)
            try:
                self._save(job)
            except Exception:   # not started: it can be asked for again at once
                self._over(job)
                raise
        drawn = threading.Lock()   # the waiting line never lands over the screen its start drew

        def run():
            result = None
            try:
                with cancellable(event):
                    with drawn:
                        with self.lock:
                            job["state"] = "running"
                            job["running_at"] = datetime.now(UTC).isoformat()   # what a cancel would lose
                            self._kept(job)
                        if announce:
                            announce(job)
                    active = _CURRENT_ID.set(job["id"])
                    try:
                        result = work()
                    finally:
                        _CURRENT_ID.reset(active)
                state = "completed"
            except JobCancelled:
                state = "cancelled"
            except Exception as exc:
                state = "failed"
                job["error_type"] = type(exc).__name__
                from .telegram_bot import _MASKER
                job["error_detail"] = _MASKER.mask(str(exc))[:400]
                job["said"] = _MASKER.mask(failure_words(exc))[:400]   # rc86 A9: what the operator is told
                if isinstance(exc, RefusalWithAction):
                    result = exc.button   # delivered once, not persisted with the job
                job["refused"] = bool(final_refusal(exc))   # fix round 3: a temporary one keeps Try again
                # fix round 1, R7: "Its log has the details" is said only of a failure the log has. One record a
                # failed job: its type, its masked text and where it was raised (no values: a traceback's own last
                # line would carry the unmasked text)
                log.warning("Job %s (%s) failed: %s: %s [raised at %s]", job["id"], title, type(exc).__name__,
                            job["error_detail"], _raised_at(exc))
            with self.lock:
                job.pop("typed", None)   # its answer comes now
                job["ended_at"] = datetime.now(UTC).isoformat()
                if isinstance(result, SavedResult):
                    job["saved_result"] = True
                    job["state"] = "completed"
                    if event.is_set():
                        result = SavedResult("The file was saved before cancellation.\n" + result.text, result.buttons)
                else:
                    job["state"] = "cancelled" if state == "completed" and event.is_set() else state
                self._kept(job)
            try:
                delivered = complete(job, result)
                job["delivery"] = "suppressed_or_unconfirmed" if delivered is False else "attempted"
            except Exception as exc:
                from .telegram_bot import _MASKER
                job["delivery"] = "failed"
                job["delivery_error"] = _MASKER.mask(str(exc))[:300]
            with self.lock:
                self._kept(job)
                self._over(job)

        try:
            executor.submit(run)
        except Exception:
            with self.lock:
                self._over(job)
                job["state"] = "failed"
                self._kept(job)
            raise
        if waiting:
            with drawn:
                behind = self.ahead(job["id"]) if job["state"] == "queued" else 0
                if behind:
                    waiting(job, behind)
        return job["id"]

    def _over(self, job) -> None:
        self.active.pop(job["id"], None)
        self.pools.pop(job["id"], None)

    def working_on(self, resource: str) -> bool:
        """Whether a job of this process about `resource` has not ended."""
        with self.lock:
            return bool(resource) and any(job["resource"] == resource for job, _ in self.active.values())

    def cancel(self, key):
        with self.lock:
            if key not in self.active:
                return False
            job, event = self.active[key]
            if job["state"] in ENDED_STATES:
                return False   # the action finished, even if its screen is still being delivered
            event.set()
            job["state"] = "cancelling"
            self._kept(job)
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
        out = {"title": job.get("title", ""), "subject": job_names.of(self.db, job)[0],
               "resource": job.get("resource", ""), "state": job.get("state", ""), "elapsed": 0.0, "spent": 0.0}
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

    def named(self, key) -> str:
        """The job's title and whom it is about ("Fetching images · Lycurgus Cup"), from its record; "" without one."""
        try:
            job = json.loads(self.db.get_setting("operator_job:" + str(key)) or "{}")
        except (ValueError, TypeError):
            return ""
        return " · ".join(x for x in (str(job.get("title") or ""), job_names.of(self.db, job)[1]) if x)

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

    def cut_off(self) -> list[str]:
        """What was typed for the jobs an earlier process did not end, each once."""
        with self.db._conn() as conn:
            rows = conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%' AND json_valid(value) "
                                "AND json_extract(value,'$.typed') IS NOT NULL ORDER BY updated_at").fetchall()
        out = []
        for row in rows:
            job = json.loads(row[0])
            if job.get("id") not in self.active and owner_state(job) == "gone":
                out.append(str(job.pop("typed")))
                job["told"] = True
                self.db.set_setting("operator_job:" + job["id"], json.dumps(job))
        return out

    def interrupted(self, since: datetime | None = None, quiet=(), *, only: str = "") -> list[dict]:
        """rc103: the jobs an earlier process did not end, last written `since`, each told once. Not those of `quiet`
        (the pages that only take a moment), nor a message being received: Telegram's record says those."""
        marks = ("queued", "running", "cancelling")
        with self.db._conn() as conn:
            rows = conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%' AND json_valid(value) AND "
                                f"(json_extract(value,'$.state') IN ({','.join('?' * len(marks))}) OR "
                                "(json_extract(value,'$.saved_result') = 1 AND "
                                "json_extract(value,'$.delivery') IS NULL)) ORDER BY updated_at",
                                marks).fetchall()
        out = []
        for row in rows:
            job = json.loads(row[0])
            kind = job_names.split(job.get("resource") or "")[0]
            if (not job.get("id") or job["id"] in self.active or job.get("told") or kind in quiet
                    or (only and kind != only) or kind == "telegram-upload" or owner_state(job) != "gone"):
                continue
            self.db.set_setting("operator_job:" + job["id"], json.dumps({**job, "told": True}))
            if since is None or str(job.get("updated_at", "")) >= since.isoformat():
                out.append(job)
        return out

    def recent(self, quiet=()):
        """This process's own jobs that have not ended, in their order, then the newest 8 others. rc103: a long one fell
        out of the list, with its Cancel, once eight pages had been opened. `quiet`: the pages that only take a moment;
        one that opened is no work done."""
        with self.lock:
            now = [dict(job) for job, _ in self.active.values()]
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
        ids = {job["id"] for job in now}
        past = [j for j in jobs if j["id"] not in ids and not (
            j["state"] == "completed" and job_names.split(j.get("resource") or "")[0] in quiet)]
        return now + sorted(past, key=lambda j: j["updated_at"], reverse=True)[:8]
