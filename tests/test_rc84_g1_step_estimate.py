"""rc84 Group 1, item 3: the step-time estimate learns from recorded step lengths, per format.

A run was set pending_approval before its progress ended (main.py _render_approve_publish), and the card's finisher
cleared the progress record before the history was read, so record_progress_history never wrote a row: step 5 said
"usually about a minute" (2 % of a 50-minute run) for ever, while the review package took five (dev 12-09, 12-13).
The Reel and the 16:9 documentary keep separate step lengths."""
from __future__ import annotations

import types

import main
from src import db as db_module
from src import telegram_bot


def _walk_steps(db, monkeypatch, run_id, at_times, end):
    """The run's progress record as the card writes it: step n first reported at at_times[n-1]."""
    now = [at_times[0]]
    monkeypatch.setattr(db_module.time, "time", lambda: now[0])
    for step, at in enumerate(at_times, start=1):
        now[0] = at
        db.set_active_progress(run_id, "T", step, 5, start_time=at_times[0])
    now[0] = end


class _Card:
    """The bot's finisher as it is: it clears the run's progress record (telegram_bot._finish_progress_card)."""

    def __init__(self, db):
        self.db = db

    def finish_progress_card(self, mid, title, run_id, success=True, error=""):
        self.db.clear_active_progress(run_id)
        return True


def _coordinator(db):
    return types.SimpleNamespace(db=db, telegram_bot=_Card(db), progress_msg_id=42)


def test_a_reel_that_reaches_review_records_its_step_lengths(db, monkeypatch):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_r", tid, content_format="reel")
    _walk_steps(db, monkeypatch, "run_r", [1000.0, 1840.0, 1846.0, 2100.0, 2500.0], end=2800.0)
    db.update_run("run_r", "pending_approval")   # the order production uses: the status flips first
    main.PipelineCoordinator._finish_progress(_coordinator(db), "T", "run_r", success=True)
    assert db.typical_step_seconds(5) == [840.0, 6.0, 254.0, 400.0, 300.0]
    assert db.get_setting("active_progress") is None   # the record still ends with the run


def test_the_next_reel_estimate_uses_the_recorded_review_step_not_the_measured_share(db, monkeypatch):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_r", tid, content_format="reel")
    _walk_steps(db, monkeypatch, "run_r", [0.0, 600.0, 1200.0, 2900.0, 2960.0], end=3260.0)
    db.update_run("run_r", "pending_approval")
    main.PipelineCoordinator._finish_progress(_coordinator(db), "T", "run_r", success=True)
    monkeypatch.undo()
    steps = telegram_bot.step_seconds(db, 5, 3000.0, "reel")
    assert steps[4] == 300.0   # five minutes, not 2 % of the run ("about a minute")
    _, _, eta = telegram_bot.progress_figures(5, 5, 3000.0, 3000.0, 120.0, steps)
    assert "longer than usual" not in eta and eta == "~3 min"


def test_a_regeneration_leaves_full_run_history_alone(db, monkeypatch):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_g", tid, content_format="reel")
    db.set_setting("regenerating:run_g", "Pictures")
    _walk_steps(db, monkeypatch, "run_g", [0.0, 5.0, 10.0, 400.0, 420.0], end=480.0)
    db.update_run("run_g", "pending_approval")
    main.PipelineCoordinator._finish_progress(_coordinator(db), "T", "run_g", success=True)
    assert db.typical_step_seconds(5) is None


def test_a_failed_run_records_nothing(db, monkeypatch):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_f", tid, content_format="reel")
    _walk_steps(db, monkeypatch, "run_f", [0.0, 5.0, 10.0, 400.0, 420.0], end=480.0)
    main.PipelineCoordinator._finish_progress(_coordinator(db), "T", "run_f", success=False, error="x")
    assert db.typical_step_seconds(5) is None


def test_the_documentary_keeps_its_own_step_lengths(db, monkeypatch):
    """The 16:9 documentary reports four of the five steps; its lengths are its own and never a Reel's."""
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_d", tid, content_format="deep_dive")
    now = [0.0]
    monkeypatch.setattr(db_module.time, "time", lambda: now[0])
    for step, at in ((1, 0.0), (2, 900.0), (3, 1500.0), (4, 2100.0)):
        now[0] = at
        db.set_active_progress("run_d", "T", step, 5, start_time=0.0)
    now[0] = 4500.0
    main._record_step_lengths(db, "run_d")
    monkeypatch.undo()
    assert db.typical_step_seconds(5, "deep_dive") == [900.0, 600.0, 600.0, 2400.0, 0.0]
    assert db.typical_step_seconds(5) is None                     # the Reel learned nothing from it
    assert telegram_bot.step_seconds(db, 5, 3000.0, "reel")[4] == 0.02 * 3000.0
    assert telegram_bot.step_seconds(db, 5, 3000.0, "deep_dive")[3] == 2400.0


def test_the_documentary_is_not_estimated_with_reel_shares(db):
    """Before it has a record of its own the documentary is not split by the Reel's measured shares."""
    assert telegram_bot.step_seconds(db, 5, 3000.0, "deep_dive") is None
    assert telegram_bot.step_seconds(db, 5, 3000.0, "reel") is not None


def test_the_live_estimate_reads_the_run_s_own_format(db, monkeypatch):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_d", tid, content_format="deep_dive")
    db.set_setting(db._progress_history_key("deep_dive"), "[[100.0, 100.0, 100.0, 700.0, 0.0]]")
    seen = []
    real = telegram_bot.step_seconds
    monkeypatch.setattr(telegram_bot, "step_seconds",
                        lambda d, t, ty, fmt="reel": seen.append(fmt) or real(d, t, ty, fmt))
    monkeypatch.setattr(telegram_bot, "typical_run_seconds", lambda **k: 1000.0)
    import time
    telegram_bot.progress_estimate(db, {"run_id": "run_d", "start_time": time.time(),
                                        "step_started": {"1": time.time()}}, 1, 5)
    assert seen == ["deep_dive"]
