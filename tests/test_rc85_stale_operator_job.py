"""rc85: a stale operator job does not block the dev stop. A job record from 2026-10-22 stayed "running" after its
process died; its PID was later held by a process whose identity could not be read ("unknown"), so live_job_count
counted it and scripts/windows_runtime.ps1 -Action Stop refused. An unreadable process still blocks for a recent
record (it may be the owner), but not for one written before this machine started or over a day ago."""
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import operator_jobs, process_state
from src.operator_jobs import Jobs, live_job_count, owner_state

NOW = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
# The dev record's shape (2026-10-22): its owner's identity is the owner's creation time.
STALE = {"id": "594713d7171d", "title": "Ask", "resource": "", "state": "running", "owner_pid": 31400,
         "owner_identity": "134371814348159532", "updated_at": "2026-10-22T23:12:11.351293+00:00"}


def _at(delta):
    return {**STALE, "id": "recent", "updated_at": (NOW - delta).isoformat()}


@pytest.fixture
def clock(monkeypatch):
    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)
    monkeypatch.setattr(operator_jobs, "datetime", _Now)
    monkeypatch.setattr(operator_jobs, "boot_time", lambda: NOW - timedelta(days=7))
    return NOW


def _count(db, *jobs):
    for job in jobs:
        db.set_setting("operator_job:" + job["id"], json.dumps(job))
    with db._conn() as conn:
        return live_job_count(conn)


def test_a_two_month_old_record_on_an_unreadable_pid_does_not_block(db, monkeypatch, clock):
    monkeypatch.setattr(process_state, "identity", lambda pid: "unknown")
    assert owner_state(STALE) == "gone"
    assert _count(db, STALE) == 0
    assert Jobs(db).recorded_state(STALE["id"]) == "interrupted"


def test_a_recent_record_on_an_unreadable_pid_still_blocks(db, monkeypatch, clock):
    monkeypatch.setattr(process_state, "identity", lambda pid: "unknown")
    job = _at(timedelta(minutes=20))
    assert owner_state(job) == "unverified"
    assert _count(db, job) == 1
    assert Jobs(db).recorded_state(job["id"]) == "unverified"


def test_a_record_written_before_the_machine_started_does_not_block(db, monkeypatch, clock):
    monkeypatch.setattr(process_state, "identity", lambda pid: "unknown")
    monkeypatch.setattr(operator_jobs, "boot_time", lambda: NOW - timedelta(hours=1))
    assert owner_state(_at(timedelta(hours=2))) == "gone"
    assert owner_state(_at(timedelta(minutes=30))) == "unverified"


def test_past_the_age_limit_even_without_a_boot_time(db, monkeypatch, clock):
    monkeypatch.setattr(process_state, "identity", lambda pid: "unknown")
    monkeypatch.setattr(operator_jobs, "boot_time", lambda: None)
    over = operator_jobs.UNKNOWN_OWNER_MAX_AGE + timedelta(minutes=1)
    assert owner_state(_at(over)) == "gone"
    assert owner_state(_at(operator_jobs.UNKNOWN_OWNER_MAX_AGE - timedelta(minutes=1))) == "unverified"
    assert operator_jobs.UNKNOWN_OWNER_MAX_AGE >= timedelta(hours=4)   # past the run deadline and its grace


def test_a_record_without_a_time_keeps_the_caution(db, monkeypatch, clock):
    monkeypatch.setattr(process_state, "identity", lambda pid: "unknown")
    job = {k: v for k, v in STALE.items() if k != "updated_at"}
    assert owner_state(job) == "unverified"


@pytest.mark.parametrize("observed,state", [(None, "gone"), ("134371814348159532", "live"), ("999", "gone")])
def test_a_readable_identity_decides_as_before(monkeypatch, clock, observed, state):
    monkeypatch.setattr(process_state, "identity", lambda pid: observed)
    assert owner_state(STALE) == state            # age does not matter when the process can be read


def test_the_boot_time_is_in_the_past():
    boot = operator_jobs.boot_time()
    assert boot is None or boot < datetime.now(UTC)
