"""rc103: the install gate counts a waiting carousel. Production, 28 December 2026: a carousel waits with no time of its
own (the carousel plan gives its slot), so the gate said idle and an install could run through its slot."""
import json
from datetime import UTC, datetime, timedelta

import pytest

from scripts import release_gate

NOW = datetime(2026, 12, 28, 18, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


@pytest.fixture
def waiting(db):
    """A waiting carousel, and a daemon that started a day ago."""
    def add(due=None):
        with db._conn() as conn:
            conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, created_at, updated_at) "
                         "VALUES ('r', 'carousel', ?, 'waiting', ?, ?)", (due, NOW.isoformat(), NOW.isoformat()))
    add()
    db.add_waiting = add
    started(db, NOW - timedelta(days=1))
    return db


def started(db, at):
    db.set_setting(release_gate.SCHEDULE_KEY, json.dumps({"time": "07:00", "timezone": "America/Edmonton"}))
    with db._conn() as conn:
        conn.execute("UPDATE settings SET updated_at = ? WHERE key = ?", (at.isoformat(), release_gate.SCHEDULE_KEY))


def planned(db, at, looked=NOW - MIN):
    db.set_setting(release_gate.CAROUSEL_KEY, json.dumps({"at": at and at.isoformat(), "looked": looked.isoformat()}))


def reasons(db):
    return release_gate.check(str(db.db_path), NOW)


@pytest.mark.parametrize("minutes, busy", [(59, True), (0, True), (-20, True), (-179, True), (-181, False),
                                           (61, False), (600, False)])
def test_a_planned_carousel_slot_is_kept_clear(waiting, minutes, busy):
    planned(waiting, NOW + minutes * MIN)
    found = reasons(waiting)
    assert bool(found) is busy and all("carousel" in r for r in found)


def test_a_slot_nothing_waits_for_any_more_holds_nothing(waiting):
    planned(waiting, NOW + 10 * MIN)
    waiting.update_scheduled_post(waiting.list_scheduled_posts(("waiting",))[0]["id"], "cancelled")
    assert reasons(waiting) == []


def test_an_own_time_counts_before_the_daemon_has_planned_it(waiting):
    planned(waiting, None)
    assert reasons(waiting) == []
    waiting.add_waiting((NOW + 30 * MIN).isoformat())
    assert len(reasons(waiting)) == 1


@pytest.mark.parametrize("record", [None, "not json", "[]", json.dumps({"at": None, "looked": None}),
                                    json.dumps({"at": None, "looked": (NOW - timedelta(hours=5)).isoformat()})])
def test_without_a_look_since_the_start_it_waits_ten_minutes_and_no_longer(waiting, record):
    if record is not None:
        waiting.set_setting(release_gate.CAROUSEL_KEY, record)
    started(waiting, NOW - 2 * MIN)
    assert len(reasons(waiting)) == 1
    started(waiting, NOW - 11 * MIN)            # no posting pass runs: paused or dead, so no carousel posts either
    assert reasons(waiting) == []


def test_a_paused_daemon_holds_no_install_for_ever(waiting):
    planned(waiting, NOW - timedelta(days=2), looked=NOW - timedelta(days=2, hours=1))
    assert reasons(waiting) == []
