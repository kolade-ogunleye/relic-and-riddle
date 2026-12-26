"""rc-runflow (2026-12-08): the end of production, after rc-progress (D-18).

1. Cancel race: the last stage boundary read the cancel flag, then wrote "pending_approval" in a separate statement. A
   Cancel tapped between them was accepted (the run was still being made) and the never-cleared flag cancelled the
   APPROVED run at its upload. Now the flip comes first and the boundary after it: request_run_cancel refuses from the
   flip, and a cancel accepted before it is honoured before the review.
2. Deadline: the 180-minute deadline was checked after a dry run's carousel draw, so a run crossing it during that draw
   stopped as timed_out with its master made and its checks passed. That last boundary is now cancel-only.
3. F-05: a dry run's review proxy (77 s in run #53, ffmpeg, no model call) is made beside its carousel drawing (7.4 min)
   instead of before it; the drawing stays where its inputs are final and its model calls the only ones. Production
   makes its proxy where it did.

The production call runs on the fixtures of tests/test_freeze_c6_opfb.py (_make_run), as
tests/test_rc_progress_2026_12_08.py drives it. Nothing calls Telegram."""
from __future__ import annotations

import threading

import pytest
from test_freeze_c6_opfb import _make_run
from test_rc_progress_2026_12_08 import _in_window
import test_ui01c_progress_panel as ui01c_tests

import main
from src import config, worker_deadline
from src.operator_jobs import JobCancelled
from src.stage_timer import StageTimer

clean_chat = ui01c_tests.clean_chat   # the clean chat (autouse), as UI-01c runs it


def _at_flip(db, monkeypatch, before=None, after=None):
    """Calls before(run_id) / after(run_id) around the write of "pending_approval"."""
    real = db.update_run

    def update_run(run_id, status, *a, **k):
        if status == "pending_approval" and before:
            before(run_id)
        out = real(run_id, status, *a, **k)
        if status == "pending_approval" and after:
            after(run_id)
        return out
    monkeypatch.setattr(db, "update_run", update_run)


def _timed(monkeypatch, seen):
    """Each stage time recorded, with whether the carousel drawing was under way and on which thread."""
    real = StageTimer.record

    def record(self, name, seconds, ok=True):
        seen.append(("stage", name, threading.current_thread() is threading.main_thread()))
        return real(self, name, seconds, ok)
    monkeypatch.setattr(StageTimer, "record", record)


# ------------------------------------------------------------------------------------------------------ 1. cancel race
def test_race_a_cancel_asked_just_before_the_flip_is_honoured_never_left_for_the_approved_run(db, monkeypatch, tmp_path,
                                                                                            curated_payload):
    asked = []
    _at_flip(db, monkeypatch, before=lambda run_id: asked.append(db.request_run_cancel(run_id)))
    with pytest.raises(JobCancelled):
        _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    assert asked == [True]                           # accepted: the run was still being made
    assert db.get_run("fu1")["status"] == "cancelled"
    assert db.get_approval("fu1") is None            # never reviewed, never approved


def test_race_a_cancel_after_the_flip_is_refused_and_no_flag_waits_for_the_approved_run(db, monkeypatch, tmp_path,
                                                                                      curated_payload):
    asked = []
    _at_flip(db, monkeypatch, after=lambda run_id: asked.append(db.request_run_cancel(run_id)))
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    assert asked == [False]
    assert db.get_setting("cancel_run:fu1") is None
    db.update_run("fu1", "approved")                 # Approve: the upload's boundary (_publish_run_locked) passes
    main.PipelineCoordinator(db)._check_cancel("fu1")
    assert db.get_run("fu1")["status"] == "approved"


# ------------------------------------------------------------------------------------------------------- 2. deadline
def test_deadline_a_run_that_crosses_it_during_the_last_draw_still_goes_to_review(db, monkeypatch, tmp_path,
                                                                               curated_payload):
    late = []
    monkeypatch.setattr(worker_deadline, "overdue", lambda run_id: bool(late))
    monkeypatch.setattr(worker_deadline, "_stopped", set())        # this process's record of a stop, for this test
    monkeypatch.setattr(main.PipelineCoordinator, "_alert", lambda self, *a, **k: None)
    _in_window(monkeypatch, lambda self, run_id: late.append(True))   # 180 minutes pass during the draw
    flipped = []
    _at_flip(db, monkeypatch, after=flipped.append)
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)   # no RunDeadlineExceeded
    assert late and flipped == ["fu1"]                # it went on to its review (the fixture's gate then holds it)
    assert db.get_run("fu1")["status"] != "timed_out" and worker_deadline.stopped_here("fu1") is False


def test_deadline_still_stops_a_run_at_every_earlier_boundary(db, monkeypatch, tmp_path, curated_payload):
    monkeypatch.setattr(worker_deadline, "overdue", lambda run_id: True)
    monkeypatch.setattr(worker_deadline, "_stopped", set())        # this process's record of a stop, for this test
    monkeypatch.setattr(main.PipelineCoordinator, "_alert", lambda self, *a, **k: None)
    seen = _in_window(monkeypatch, lambda self, run_id: pytest.fail("a run past its deadline draws nothing"))
    with pytest.raises(worker_deadline.RunDeadlineExceeded):
        _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    assert db.get_run("fu1")["status"] == "timed_out"
    assert not [c for c in seen if c[0] == "draw"]


# ------------------------------------------------------------------------------------- 3. F-05: proxy beside the draw
def test_parallel_the_review_proxy_is_made_while_the_carousel_is_drawn_and_both_end_before_the_review(
        db, monkeypatch, tmp_path, curated_payload):
    started, made = threading.Event(), threading.Event()

    def inside(self, run_id):
        seen.append(("draw started",))
        started.set()
        made.wait(60)                                 # the proxy is made while the drawing is under way
        seen.append(("draw ended", made.is_set()))
    seen = _in_window(monkeypatch, inside)
    _timed(monkeypatch, seen)
    real_record = StageTimer.record

    def record(self, name, seconds, ok=True):
        if name == "review_proxy":
            started.wait(60)                          # the fixture's proxy is instant: it ends once the drawing began
        real_record(self, name, seconds, ok)
        if name == "review_proxy":
            made.set()
    monkeypatch.setattr(StageTimer, "record", record)
    _at_flip(db, monkeypatch, before=lambda run_id: seen.append(("flip",)))
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    order = [c[0] if c[0] != "stage" else c[1] for c in seen]
    assert ("draw ended", True) in seen, seen
    proxies = [c for c in seen if c[:2] == ("stage", "review_proxy")]
    assert len(proxies) == 1 and proxies[0][2] is False          # made once, beside the drawing (not on this thread)
    note = seen.index(("note", 5, "drawing the carousel for review"))
    assert note < order.index("draw started") < order.index("review_proxy") < order.index("draw ended")
    assert order.index("draw ended") < order.index("flip") < order.index("finish")   # joined before the review
    assert [c for c in seen if c[:2] == ("note", 5)] == [("note", 5, "drawing the carousel for review")]


def test_parallel_after_a_repair_render_the_carousel_and_the_proxy_are_made_once_from_the_last_master(
        db, monkeypatch, tmp_path, curated_payload):
    feedback = iter(["Scene 1: the picture is too dark to read."])
    monkeypatch.setattr(main, "audit_scene_feedback", lambda healing: next(feedback, ""))
    seen = _in_window(monkeypatch, lambda self, run_id: None)
    _timed(monkeypatch, seen)
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    order = [c[0] if c[0] != "stage" else c[1] for c in seen]
    assert order.count("draw") == 1 and order.count("review_proxy") == 1, order
    assert "master_render_attempt2" in order                    # the repair pass rendered again
    assert order.index("master_render_attempt2") < order.index("draw")
    assert order.index("master_render_attempt2") < order.index("review_proxy")


# ----------------------------------------------------------------------------- rc97: production shows its slides too
def test_production_draws_its_slides_beside_the_proxy_and_both_are_done_before_the_review(
        db, monkeypatch, tmp_path, curated_payload):
    import src.release as release
    monkeypatch.setattr(config, "CAROUSEL_DAYS", (0, 1, 2, 3, 4, 5, 6))
    seen = _in_window(monkeypatch, lambda self, run_id: seen.append(("drawn", run_id)))
    _timed(monkeypatch, seen)
    real = release.write_release_report
    monkeypatch.setattr(release, "write_release_report",
                        lambda run, dry_run=False: seen.append(("report", run["status"])) or real(run, dry_run=dry_run))
    _at_flip(db, monkeypatch, before=lambda run_id: seen.append(("flip",)))
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=False)
    order = [c[0] if c[0] != "stage" else c[1] for c in seen]
    assert order.count("drawn") == order.count("review_proxy") == 1, order
    assert order.index("report") < order.index("drawn") < order.index("flip") < order.index("finish")
    assert order.index("review_proxy") < order.index("flip")
    assert ("report", "producing") in seen


def test_production_without_carousel_days_makes_only_its_proxy(db, monkeypatch, tmp_path, curated_payload):
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ())
    seen = _in_window(monkeypatch, lambda self, run_id: pytest.fail("no slot will ever post these slides"))
    _timed(monkeypatch, seen)
    _at_flip(db, monkeypatch, before=lambda run_id: seen.append(("flip",)))
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=False)
    order = [c[0] if c[0] != "stage" else c[1] for c in seen]
    assert order.index("review_proxy") < order.index("flip")
    assert not [c for c in seen if c[0] == "draw" or c[:2] == ("note", 5)]
