"""The dashboard said "⚠️ Last heartbeat …: overdue, the daemon may not be running" while the daemon ran (2026-12-19).

Root cause: the heartbeat was recorded only by the daemon's daily cron job (misfire grace one hour). Production was
down 17 Dec 09:31-16:58 UTC, over the 08:00 beat; the daemon that started at 16:58 had no beat until the next day's,
so from 26 h after the 16 Dec beat (control.HEARTBEAT_DUE) its own dashboard said it may not be running. Now the
daemon beats as it starts, and a beat missed while the machine slept runs when it wakes (no grace limit)."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import control
from tests import test_daemon_wiring as wiring
from tests.test_daemon_wiring import FakeScheduler


@pytest.fixture
def daemon_env(monkeypatch):
    """tests/test_daemon_wiring.py's harness: a scheduler that stops at once, stand-in bot and coordinator."""
    FakeScheduler.instances.clear()
    import apscheduler.schedulers.blocking as blocking
    monkeypatch.setattr(blocking, "BlockingScheduler", FakeScheduler)
    bot = SimpleNamespace(register_commands=lambda: None, is_configured=lambda: False, notify=lambda *a, **k: None,
                          show_dashboard=lambda *a, **k: None, warm_up=lambda: None, _api=lambda *a, **k: {},
                          send_photo=None, send_audio=None, delete_message=None, chat_id="1")
    coordinator = SimpleNamespace(telegram_bot=bot, db=SimpleNamespace(), topic_engine=None,
                                  audio_engine=SimpleNamespace(voice_quota=lambda: None), post_due=lambda: None,
                                  confirm_posted=None, confirm_not_posted=None, simulate_publish=None)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "make_command_handler", lambda *a, **k: wiring._stand_in_handler())
    monkeypatch.setattr(main, "is_paused", lambda db: False)
    monkeypatch.setattr("src.control.startup_dashboard_card", lambda *a, **k: ("", []))
    return coordinator


def test_a_daemon_started_after_its_beat_time_is_not_said_overdue(daemon_env, db, monkeypatch):
    daemon_env.db = db
    db.set_setting(control.HEARTBEAT_KEY, (datetime.now(UTC) - timedelta(hours=27)).isoformat())   # the 16 Dec beat
    assert "overdue" in control.heartbeat_line(db)
    assert main.main(["daemon", "--time", "07:00"]) == 0
    line = control.heartbeat_line(db)
    assert line.startswith("💓 Last heartbeat") and "overdue" not in line


def test_the_daily_beat_runs_after_a_sleep_however_late(daemon_env):
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = FakeScheduler.instances[-1].jobs
    beat = next(k for f, t, k in jobs if getattr(f, "__name__", "") == "heartbeat")
    assert beat["misfire_grace_time"] is None and beat["coalesce"] is True


def test_a_start_up_beat_that_cannot_be_recorded_does_not_stop_the_daemon(daemon_env):
    """The harness's database has no settings table (SimpleNamespace): the start goes on, the daily beat is kept."""
    assert main.main(["daemon", "--time", "07:00"]) == 0
