"""rc-progress (D-18, 2026-12-08): the progress panel lives until the review is sent, and home follows the run.

The dev runs of 7-8 December lost their progress panel about 7 minutes before the review arrived:
_render_approve_publish set the run "pending_approval" before the release report and the dry run's carousel draw,
so the reaper deleted the panel 30 s later, the panel took no more edits and Progress said "Nothing is being made right
now". Home's "⏳ Making … step N of M" line was drawn once and kept "step 1 of 5" through steps 2-5 and after the run
ended.

The production call runs on the fixtures of tests/test_freeze_c6_opfb.py (its _make_run); the clean chat on the fake
Bot API of tests/test_ui01c_progress_panel.py and the D-13 checks of tests/test_cand15_followups_2026_12_07.py. Nothing
calls Telegram."""
from __future__ import annotations

import time

import pytest
from test_cand15_followups_2026_12_07 import _edits, _Flaky
from test_freeze_c6_opfb import _make_run
import test_ui01c_progress_panel as ui01c_tests

import main
from src import process_state
from src.control import make_command_handler

clean_chat = ui01c_tests.clean_chat   # the clean chat (autouse), as UI-01c runs it


class _Crash(BaseException):
    """The worker process ending inside the window (nothing in the run catches it, as nothing catches a kill)."""


def _in_window(monkeypatch, inside):
    """_make_run with the dry run's carousel draw replaced by `inside(run_id)`; returns the calls in order."""
    seen: list = []

    def draw(self, run_id, run_dir, payload, dry_run=True):
        seen.append(("draw", self.db.get_run(run_id)["status"]))
        return inside(self, run_id)

    def note(self, run_id, title, step, text):
        seen.append(("note", step, text))

    real_finish = main.PipelineCoordinator._finish_progress

    def finish(self, title, run_id, success, error=""):
        seen.append(("finish", self.db.get_run(run_id)["status"]))
        return real_finish(self, title, run_id, success, error)
    monkeypatch.setattr(main.PipelineCoordinator, "_draw_carousel_for_review", draw)
    monkeypatch.setattr(main.PipelineCoordinator, "_progress_note", note)
    monkeypatch.setattr(main.PipelineCoordinator, "_finish_progress", finish)
    return seen


def test_order_the_run_is_producing_with_a_live_record_through_the_carousel_draw(db, monkeypatch, tmp_path,
                                                                               curated_payload):
    """Inside the draw the run is still being made and its progress record is live; the panel says what the last
    minutes are; pending_approval is written after the draw and before the finisher, which clears the record."""
    db.set_active_progress("fu1", "Topic", 5, 5, details="review video, final copy check and release report")
    live = []
    seen = _in_window(monkeypatch, lambda self, run_id: live.append(self.db.get_active_progress()) or None)
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    assert ("draw", "producing") in seen, seen
    assert live and live[0] and live[0]["run_id"] == "fu1" and live[0]["step"] == 5
    note, draw, finish = (seen.index(c) for c in (("note", 5, "drawing the carousel for review"),
                                                  ("draw", "producing"), ("finish", "pending_approval")))
    assert note < draw < finish
    assert db.get_active_progress() is None


def test_order_production_writes_pending_approval_only_at_the_finisher(db, monkeypatch, tmp_path, curated_payload):
    """Production (rc97: its carousel is drawn for the review too): the release report and the provenance ledger still
    run while the run is being made; the review status comes with the finisher."""
    import src.release as release
    statuses = []
    real = release.write_release_report
    monkeypatch.setattr(release, "write_release_report",
                        lambda run, dry_run=False: statuses.append(run["status"]) or real(run, dry_run=dry_run))
    seen = _in_window(monkeypatch, lambda self, run_id: None)
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=False)
    assert statuses == ["producing"] and ("draw", "producing") in seen
    assert [c for c in seen if c[0] == "finish"][0] == ("finish", "pending_approval")


def test_reaper_and_progress_a_run_in_post_production_keeps_its_panel_and_is_shown(db, monkeypatch, tmp_path,
                                                                                curated_payload):
    """During the carousel draw: the renderer's reaper (well past its 30 s grace) leaves the panel, the panel still
    takes an edit, and Progress shows the run, not "Nothing is being made right now"."""
    from test_ui01c_progress_panel import make_bot
    bot, fake = make_bot(db, monkeypatch)
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "")
    found = {}

    def inside(self, run_id):
        mid = bot.send_progress_card(run_id, "Topic")
        found["reaped"] = bot.reap_progress_panels(now=time.time() + 600)
        found["kept"] = mid not in fake.deleted
        found["edited"] = bot.update_progress_card(mid, 5, 5, "Topic", run_id, "drawing the carousel for review")
        found["progress"] = str(handler("progress", ""))
    _in_window(monkeypatch, inside)
    _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    assert found["reaped"] == 0 and found["kept"] and found["edited"]
    assert "Nothing is being made" not in found["progress"]
    assert "Step 5 of 5" in found["progress"] and "drawing the carousel for review" in found["progress"]


def test_crash_inside_the_window_is_an_interrupted_run(db, monkeypatch, tmp_path, curated_payload):
    """The worker dies during the carousel draw: the start-up check (reconcile_interrupted_runs) finds the run still
    being made by a dead process, marks it interrupted and puts its topic back, never a pending_approval run with no
    review request."""
    from src.telegram_bot import INTERRUPTED_ERROR
    db.set_active_progress("fu1", "Topic", 5, 5)

    def crash(self, run_id):
        raise _Crash()
    _in_window(monkeypatch, crash)
    with pytest.raises(_Crash):
        _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    monkeypatch.setattr(process_state, "identity", lambda pid: None)   # its process has ended
    assert main.reconcile_interrupted_runs(db) == ["fu1"]
    run = db.get_run("fu1")
    assert run["status"] == "failed" and run["error"] == INTERRUPTED_ERROR
    assert db.get_setting("active_progress") is None


def test_a_cancel_asked_during_the_draw_is_honoured_before_the_review(db, monkeypatch, tmp_path, curated_payload):
    """The panel's Cancel works while it is up (request_run_cancel accepts only a run being made): honoured at the
    boundary after the draw, never left to cancel the approved run at its upload."""
    from src.operator_jobs import JobCancelled
    seen = _in_window(monkeypatch, lambda self, run_id: self.db.request_run_cancel(run_id) and None)
    with pytest.raises(JobCancelled):
        _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=True)
    assert db.get_run("fu1")["status"] == "cancelled"
    assert ("finish", "cancelled") in seen


# ------------------------------------------------------------------------------------------------ home follows the run
def _home_while_making(db, tmp_path, monkeypatch, step=1):
    from test_rc_uifix_2026_12_07 import Inline
    from test_ui01b_dashboard_in_place import a_pending_review
    from test_ui01c_progress_panel import a_run
    from test_ui01e_review_panel import make_bot
    bot, fake = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: Inline())
    monkeypatch.setattr(bot, "_pages", lambda: Inline())
    monkeypatch.setattr(bot, "start_progress_ticker", lambda run_id: None)
    a_pending_review(db, tmp_path, "run_one", expires=1_900_000_000.0)
    run = a_run(db, "making")
    db.set_active_progress(run, "Title making", step, 5)
    dash = bot.show_dashboard()
    bot.layout.tick(force=True)
    return bot, fake, dash, run


def _home(fake, bot, dash):
    return fake.messages[bot._current_panel(dash)]["text"]


def test_dashboard_follows_a_step_change_and_the_run_ending_without_posting_or_a_storm(db, tmp_path, monkeypatch):
    bot, fake, dash, run = _home_while_making(db, tmp_path, monkeypatch)
    assert "⏳ Making " in _home(fake, bot, dash) and "· step\u00a01\u00a0of\u00a05" in _home(fake, bot, dash)
    fake.calls.clear()
    t = time.time() + 10
    for second in range(0, 30):                       # nothing changed: home is not drawn again
        bot.layout.draw_reviews(t + second)
    assert _edits(fake) == []
    db.set_active_progress(run, "Title making", 3, 5)   # the worker reached step 3
    for second in range(30, 60):
        bot.layout.draw_reviews(t + second)
    assert "· step\u00a03\u00a0of\u00a05" in _home(fake, bot, dash)
    assert len(_edits(fake)) == 1                     # one redraw for the step change, not one a check
    db.update_run(run, "pending_approval")              # production ended: the line goes
    for second in range(60, 90):
        bot.layout.draw_reviews(t + second)
    assert "⏳ Making" not in _home(fake, bot, dash) and "step\u00a03\u00a0of\u00a05" not in _home(fake, bot, dash)
    assert len(_edits(fake)) == 2
    assert not [c for c in fake.calls if c[0].startswith("send")]


def test_dashboard_a_lasting_passing_error_is_retried_once_per_30_seconds_and_never_posts(db, tmp_path, monkeypatch):
    bot, fake, dash, run = _home_while_making(db, tmp_path, monkeypatch)
    flaky = _Flaky(fake)
    monkeypatch.setattr(bot, "_api", flaky)
    rebuilds = []
    monkeypatch.setattr(bot.layout, "rebuild", lambda *a, **k: rebuilds.append(a))
    db.set_active_progress(run, "Title making", 2, 5)
    fake.calls.clear()
    t = time.time() + 10
    for second in range(0, 300):
        bot.layout.draw_reviews(t + second)
        bot._repost_if_asked()
    assert 1 < len(_edits(fake)) <= 300 / bot.REVIEWS_REDRAW_SECONDS + 1, len(_edits(fake))
    assert not [c for c in fake.calls if c[0].startswith("send")]
    assert rebuilds == [] and getattr(bot, "_repost_from", None) is None
    flaky.fail = 0
    for second in range(300, 340):
        bot.layout.draw_reviews(t + second)
    assert "· step\u00a02\u00a0of\u00a05" in _home(fake, bot, dash)


def test_dashboard_control_a_screen_the_operator_opened_is_left_alone(db, tmp_path, monkeypatch):
    from test_rc_uifix_2026_12_07 import press
    bot, fake, dash, run = _home_while_making(db, tmp_path, monkeypatch)
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "", send_photo=bot.send_photo)
    press(bot, "cstat:", bot._current_panel(dash), handler, 77)            # Status open
    shown = _home(fake, bot, dash)
    db.set_active_progress(run, "Title making", 4, 5)
    bot.layout.tick(force=True)
    assert _home(fake, bot, dash) == shown


def test_dashboard_the_check_is_one_lean_statement_that_reads_no_script(db, tmp_path, monkeypatch):
    from test_cand15_followups_2026_12_07 import _statements
    bot, fake, dash, run = _home_while_making(db, tmp_path, monkeypatch, step=2)
    seen = _statements(monkeypatch)
    assert db.active_progress_step() == (run, 2, 5)
    selects = [s for s in seen if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1 and "script_payload" not in selects[0], seen
    bot.draw_reviews_dashboard(1000.0)                  # home is built and compared once ...
    seen.clear()
    assert not bot.draw_reviews_dashboard(1010.0)
    assert not [s for s in seen if "script_payload" in s], seen   # ... then only its quick facts


def test_dashboard_a_home_that_still_disagrees_is_drawn_at_most_once_per_30_seconds(db, tmp_path, monkeypatch):
    """Storm guard: if a drawn home still did not match the record (its builder and the check disagreeing), each
    successful edit is a new revision; the step's redraw is still asked at most once per REVIEWS_REDRAW_SECONDS."""
    bot, fake, dash, run = _home_while_making(db, tmp_path, monkeypatch)
    # never what the record says
    drawn = _home(fake, bot, dash).replace("step\u00a01\u00a0of\u00a05", "step\u00a02\u00a0of\u00a06")
    monkeypatch.setattr(bot, "_home_again", lambda shown: (drawn, bot._content[bot._current_panel(dash)][1]))
    db.set_active_progress(run, "Title making", 3, 5)
    fake.calls.clear()
    t = time.time() + 10
    for second in range(0, 120):
        bot.layout.draw_reviews(t + second)
    assert 1 <= len(_edits(fake)) <= 120 / bot.REVIEWS_REDRAW_SECONDS + 1, len(_edits(fake))
    assert not [c for c in fake.calls if c[0].startswith("send")]
