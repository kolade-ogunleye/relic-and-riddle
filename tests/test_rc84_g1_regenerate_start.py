"""rc84 Group 1, item 6: "Regenerate did not start" is said only when the regeneration really did not start.

The condition scan runs every 20 s. A run sent back with Regenerate stays "regenerate" until its new version's row is
written, after the worker is launched and has waited for the reason chip (up to two minutes), so a scan in that gap
posted a Needs-you item that resolved itself seconds later (production 18 Dec: Hal, notice at 17:37:13Z, new run at
17:37:21Z; Colossi's "Make a new version" at 20:07:32Z). The check now waits for the run's own start record (written
by the regeneration before it waits for the reason) and, before that, a grace counted from the tap."""
from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest

import main
from src import control
from src import notice_conditions as conditions

TITLE = "The new version did not start"


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


@pytest.fixture
def sent_back(db, tmp_path):
    """A reviewed run the operator sent back with Regenerate at `tap` (now), its new version not begun."""
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_hal", tid)
    db.record_approval("run_hal", tid)
    db.update_approval_decision("run_hal", "regenerate", decided_by="op")
    db.update_run("run_hal", "regenerate", master_video_path=str(tmp_path / "master.mp4"))
    tap = time.time()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at=? WHERE run_id='run_hal'", (_iso(tap),))
        conn.execute("UPDATE approvals SET decision_timestamp=? WHERE run_id='run_hal'", (_iso(tap),))
    return tid, tap


def _said(db, monkeypatch, at: float) -> bool:
    monkeypatch.setattr(control.clock, "time", lambda: at)
    return any(item["title"] == TITLE for item in conditions._late(db))


def test_the_scan_seconds_after_the_tap_says_nothing(db, monkeypatch, sent_back):
    """The production race: scans at 0, 8 and 20 s after the tap, before the worker wrote anything."""
    _, tap = sent_back
    assert not any(_said(db, monkeypatch, tap + s) for s in (0, 8, 20, 60, 179))


def test_while_the_worker_waits_for_the_reason_it_still_says_nothing(db, monkeypatch, sent_back):
    _, tap = sent_back
    db.set_setting(control.REGEN_STARTING_PREFIX + "run_hal", str(tap + 30))   # the worker began 30 s after the tap
    assert not any(_said(db, monkeypatch, tap + s) for s in (40, 150, 400, 30 + control.REGEN_STARTING_SECONDS - 1))


def test_once_the_new_version_exists_nothing_is_said(db, monkeypatch, sent_back):
    tid, tap = sent_back
    db.create_run("run_hal_2", tid)    # the run's own start: the topic was made again since
    assert not _said(db, monkeypatch, tap + 3600)


def test_a_regeneration_that_never_started_is_said_after_the_grace(db, monkeypatch, sent_back):
    _, tap = sent_back
    assert _said(db, monkeypatch, tap + control.REGEN_TAP_GRACE_SECONDS + 1)


def test_a_worker_that_died_while_starting_is_said_once_its_record_is_stale(db, monkeypatch, sent_back):
    _, tap = sent_back
    db.set_setting(control.REGEN_STARTING_PREFIX + "run_hal", str(tap + 30))
    assert _said(db, monkeypatch, tap + 30 + control.REGEN_STARTING_SECONDS + 1)


def test_the_regeneration_writes_its_start_record_before_the_reason_wait_and_removes_it(db, monkeypatch, sent_back):
    """regenerate_from: the record is there while the reason is awaited and the new run is made, gone after."""
    seen = {}

    class Coordinator:
        def __init__(self):
            self.db = db

        def _await_reason(self, run_id):
            seen["waiting"] = db.get_setting(control.REGEN_STARTING_PREFIX + run_id)
            return {}

        def run_cycle(self, *a, **k):
            seen["making"] = db.get_setting(control.REGEN_STARTING_PREFIX + "run_hal")
            raise RuntimeError("the new version failed to start")

    with pytest.raises(RuntimeError):
        main.PipelineCoordinator.regenerate_from(Coordinator(), "run_hal")
    assert seen["waiting"] and seen["making"]
    assert db.get_setting(control.REGEN_STARTING_PREFIX + "run_hal") is None


def test_make_again_after_a_rejection_is_unchanged(db, monkeypatch, tmp_path):
    """A rejected run is offered Make again at once: no grace (it is not waiting for anything). rc92: on History, where
    you find what you rejected; no message says what you just did."""
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_rej", tid)
    db.update_run("run_rej", "rejected", master_video_path=str(tmp_path / "m.mp4"))
    monkeypatch.setattr(control.clock, "time", time.time)
    assert [r["run_id"] for r in control.rerenderable_runs(db)] == ["run_rej"] and not conditions._late(db)
    buttons = control.history_details(db, db.run_key("run_rej"))[1]
    assert any(b["callback_data"].startswith("rerender:") for row in buttons for b in row)
