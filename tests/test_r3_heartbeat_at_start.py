"""The dashboard said "⚠️ Last heartbeat …: overdue, the daemon may not be running" while the daemon ran (2026-12-19).

Root cause: the heartbeat was recorded only by the daemon's daily cron job (misfire grace one hour). Production was
down 17 Dec 09:31-16:58 UTC, over the 08:00 beat; the daemon that started at 16:58 had no beat until the next day's,
so from 26 h after the 16 Dec beat (control.HEARTBEAT_DUE) its own dashboard said it may not be running. Now a daemon
that stays up 10 minutes keeps its start under its own key (review round 1, M5: not the beat's), which excuses the
overdue line only until the first beat due since that start; a beat missed while the machine slept runs when it
wakes (no grace limit). A daemon that keeps restarting, or whose daily job never runs, still goes overdue."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import config, control, local_time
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


def _stayed_up_job():
    return next(f for f, t, k in FakeScheduler.instances[-1].jobs if getattr(f, "__name__", "") == "stayed_up")


def _beat(db, hours_ago):
    db.set_setting(control.HEARTBEAT_KEY, (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat())


def test_a_daemon_that_stayed_up_after_its_beat_time_is_not_said_overdue(daemon_env, db, monkeypatch):
    daemon_env.db = db
    monkeypatch.setattr(config, "HEARTBEAT_TIME", (datetime.now(UTC) + timedelta(hours=3)).astimezone(
        local_time.zone()).strftime("%H:%M"), raising=False)          # its next beat is 3 h away
    _beat(db, 27)                                                      # the 16 Dec beat
    assert "overdue" in control.heartbeat_line(db)
    assert main.main(["daemon", "--time", "07:00"]) == 0
    assert "overdue" in control.heartbeat_line(db)                     # not before it has stayed up
    _stayed_up_job()()                                                 # 10 minutes later
    line = control.heartbeat_line(db)
    assert "overdue" not in line and "daemon up since" in line and line.startswith("💓 Last heartbeat")
    assert db.get_setting(control.HEARTBEAT_KEY) < db.get_setting(control.DAEMON_UP_KEY)   # the beat's key untouched


def test_a_daemon_whose_daily_job_never_runs_still_goes_overdue(db, monkeypatch):
    """Up since 30 h ago, its first beat since then long past with no beat: overdue as before."""
    monkeypatch.setattr(config, "HEARTBEAT_TIME", (datetime.now(UTC) - timedelta(hours=5)).astimezone(
        local_time.zone()).strftime("%H:%M"), raising=False)
    _beat(db, 60)
    control.record_daemon_up(db, datetime.now(UTC) - timedelta(hours=30))
    assert "overdue" in control.heartbeat_line(db)


def test_restarts_never_move_the_kept_start_on(db, monkeypatch):
    """A daemon restarting every few hours (each staying up) keeps the first start since the beat: once the first
    beat due since then has passed without a beat, it is overdue however recent the last restart."""
    monkeypatch.setattr(config, "HEARTBEAT_TIME", (datetime.now(UTC) - timedelta(hours=5)).astimezone(
        local_time.zone()).strftime("%H:%M"), raising=False)
    _beat(db, 50)
    control.record_daemon_up(db, datetime.now(UTC) - timedelta(hours=29))
    control.record_daemon_up(db, datetime.now(UTC) - timedelta(minutes=20))   # a later restart
    assert "overdue" in control.heartbeat_line(db)
    control.record_heartbeat(db)                                             # the daily job ran
    control.record_daemon_up(db, datetime.now(UTC))                          # a start after it is kept again
    assert control.heartbeat_line(db).startswith("💓 Last heartbeat")


def test_a_crash_looping_daemon_records_no_start(daemon_env, db):
    """Each start that ends before DAEMON_UP_AFTER records nothing (the job never ran): overdue after 26 h."""
    daemon_env.db = db
    _beat(db, 27)
    for _ in range(3):
        assert main.main(["daemon", "--time", "07:00"]) == 0
    assert db.get_setting(control.DAEMON_UP_KEY) is None and "overdue" in control.heartbeat_line(db)


def test_the_daily_beat_runs_after_a_sleep_however_late(daemon_env):
    assert main.main(["daemon", "--time", "07:00"]) == 0
    jobs = FakeScheduler.instances[-1].jobs
    beat = next(k for f, t, k in jobs if getattr(f, "__name__", "") == "heartbeat")
    assert beat["misfire_grace_time"] is None and beat["coalesce"] is True
    up = next((t, k) for f, t, k in jobs if getattr(f, "__name__", "") == "stayed_up")
    assert up[0] == "date" and up[1]["run_date"] - datetime.now(UTC) <= control.DAEMON_UP_AFTER


def test_a_start_that_cannot_be_recorded_does_not_stop_the_daemon(daemon_env):
    """The harness's database has no settings table (SimpleNamespace): the job logs and the daemon goes on."""
    assert main.main(["daemon", "--time", "07:00"]) == 0
    _stayed_up_job()()
