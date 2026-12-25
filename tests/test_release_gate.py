"""
tests/test_release_gate.py
==========================
The release deployer stops production only when nothing is in flight, and the daemon reports
what the deployer did.
"""

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from scripts import release_gate

NOW = datetime(2026, 10, 23, 18, 0, tzinfo=timezone.utc)  # 12:00 in Edmonton


@pytest.fixture
def prod_db(db):
    db.set_setting("daemon_schedule", json.dumps({"time": "07:00", "timezone": "America/Edmonton"}))
    return db


def _run(db, run_id, status):
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    db.update_run(run_id, status)


def test_an_idle_production_is_idle(prod_db):
    assert release_gate.check(str(prod_db.db_path), NOW) == []


@pytest.mark.parametrize("status", ["producing", "pending_approval", "approved"])
def test_a_run_in_flight_keeps_production_busy(prod_db, status):
    _run(prod_db, "run_a", status)
    assert any("run_a" in r for r in release_gate.check(str(prod_db.db_path), NOW))


@pytest.mark.parametrize("status", ["published", "simulated", "failed", "cancelled"])
def test_finished_runs_do_not(prod_db, status):
    _run(prod_db, "run_a", status)
    assert release_gate.check(str(prod_db.db_path), NOW) == []


def test_an_open_review_alone_keeps_production_idle(prod_db):
    # QF-70: an undecided review is stored and resumed after the restart; it held every release for up to a day
    _run(prod_db, "run_a", "simulated")
    prod_db.record_approval("run_a", prod_db.list_all_topics()[0]["id"])
    assert not any("review" in r for r in release_gate.check(str(prod_db.db_path), NOW))


def test_a_post_due_within_the_hour_keeps_production_busy(prod_db):
    with prod_db._conn() as conn:
        for due in (NOW + timedelta(minutes=30), NOW + timedelta(hours=5)):
            conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, created_at, updated_at) "
                         "VALUES ('r', 'reel', ?, 'pending', ?, ?)", (due.isoformat(), NOW.isoformat(), NOW.isoformat()))
    reasons = release_gate.check(str(prod_db.db_path), NOW)
    assert len(reasons) == 1 and "reel" in reasons[0]


@pytest.mark.parametrize("local, busy", [("06:50", True), ("07:10", True), ("06:20", False), ("06:10", False), ("07:20", False)])
def test_the_daily_run_window_is_kept_clear(prod_db, local, busy):
    from zoneinfo import ZoneInfo
    hour, minute = (int(x) for x in local.split(":"))
    now = datetime(2026, 10, 23, hour, minute, tzinfo=ZoneInfo("America/Edmonton"))
    assert bool(release_gate.check(str(prod_db.db_path), now)) is busy


def test_a_daemon_job_lease_keeps_production_busy_until_released(prod_db):
    with main.busy_lease(prod_db, "the improvement cycle"):
        assert any("improvement cycle" in r for r in release_gate.check(str(prod_db.db_path)))
    assert not any("improvement" in r for r in release_gate.check(str(prod_db.db_path)))


def test_a_lease_left_by_a_dead_process_is_cleared_at_startup(prod_db):
    prod_db.set_setting("busy:the production run", json.dumps({"pid": 1, "started": NOW.isoformat()}))
    main.clear_busy_leases(prod_db)
    assert release_gate.check(str(prod_db.db_path), NOW) == []


def test_unreadable_state_is_never_idle(tmp_path, capsys):
    assert release_gate.main(["--db", str(tmp_path / "missing.db")]) == 2
    assert json.loads(capsys.readouterr().out)["idle"] is False


def test_the_gate_runs_without_the_application_settings(prod_db):
    # It runs under the deployer's account, which cannot read .env: importing src would load it.
    out = subprocess.run([sys.executable, "-I", str(Path(release_gate.__file__)), "--db", str(prod_db.db_path)],
                         capture_output=True, text=True)
    assert out.returncode in (0, 3), out.stderr
    import re
    source = Path(release_gate.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+src\b", source, re.M)


@pytest.mark.parametrize("outcome, expected", [("deployed", "Version v1.0.0-rc10 runs"),
                                               ("rolled_back", "was not installed")])
def test_the_daemon_reports_the_deployers_outcome_once(db, monkeypatch, tmp_path, outcome, expected):
    receipt = tmp_path / "release.json"
    receipt.write_text(json.dumps({"tag": "v1.0.0-rc10", "outcome": outcome, "previous": "v1.0.0-rc9",
                                   "running": "v1.0.0-rc9", "reason": "the test suite failed", "at": "2026-10-23T18:00:00Z"}),
                       encoding="utf-8")
    monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(receipt))
    sent = []
    bot = SimpleNamespace(notify=lambda text, *a, **k: sent.append(text))
    main.announce_release(db, bot)
    main.announce_release(db, bot)  # a restart without a new deployment says nothing again
    assert len(sent) == 1 and expected in sent[0] and "rc10" in sent[0]


@pytest.mark.parametrize("outcome, extra, expected, absent", [
    # a refusal, as before: no "retry" in the receipt
    ("rolled_back", {}, ["was not installed", "is back on v1.0.0-rc9", "It is not tried again"],
     ["is tried again", "paused"]),
    # a window try that could not finish: one short line with the next try in the operator's zone (R3 review L4)
    ("rolled_back", {"retry": True, "where": "window", "attempt": 1, "attempts_max": 2, "paused": False,
                     "next_at": "2026-12-18T18:15:00Z"},
     ["is not installed yet", "its check could not finish", "is back on v1.0.0-rc9",
      "is tried again after 12:15 ABT"],
     ["is not tried again", "was not installed", "cut it short"]),
    # a window try a restart or power loss cut short: says so, not "could not finish its check" (R3 review R2-L2)
    ("rolled_back", {"retry": True, "where": "window", "attempt": 1, "attempts_max": 2, "paused": False,
                     "interrupted": "holding", "next_at": "2026-12-18T18:15:00Z"},
     ["is not installed yet", "a restart or a power loss cut it short", "is back on v1.0.0-rc9",
      "is tried again after 12:15 ABT"],
     ["check could not finish", "is not tried again", "was not installed"]),
    # a window try that could not be recorded: paused fail-safe, in full (R3 review R2-L1)
    ("rolled_back", {"retry": True, "where": "window", "attempt": 1, "attempts_max": 2, "paused": True,
                     "unrecorded": True},
     ["was not installed", "is back on v1.0.0-rc9", "could not be recorded", "paused, not refused",
      "/deploy tries it again"],
     ["is not tried again", "1 times"]),
    # the second window try that could not finish: paused until /deploy, in full
    ("rolled_back", {"retry": True, "where": "window", "attempt": 2, "attempts_max": 2, "paused": True},
     ["was not installed", "is back on v1.0.0-rc9", "2 times in a row", "paused, not refused",
      "/deploy tries it again"],
     ["is not tried again"]),
    # the sixth beside production: nothing was installed, production never stopped
    ("paused", {"retry": True, "where": "beside", "attempt": 6, "attempts_max": 6, "paused": True},
     ["Version v1.0.0-rc10 is paused", "stays on v1.0.0-rc9", "6 times in a row", "paused, not refused",
      "/deploy tries it again"],
     ["is not tried again", "was not installed"]),
])
def test_a_check_that_could_not_finish_is_announced_as_tried_again_not_refused(db, monkeypatch, tmp_path, outcome,
                                                                                extra, expected, absent):
    from src import config
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    receipt = tmp_path / "release.json"
    receipt.write_text(json.dumps({"tag": "v1.0.0-rc10", "outcome": outcome, "previous": "v1.0.0-rc9",
                                   "running": "v1.0.0-rc9", "reason": "the release check could not finish (exit 3)",
                                   "at": "2026-12-18T18:00:00Z", **extra}), encoding="utf-8")
    monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(receipt))
    sent = []
    main.announce_release(db, SimpleNamespace(notify=lambda text, *a, **k: sent.append(text)))
    assert len(sent) == 1
    for words in expected:
        assert words in sent[0]
    for words in absent:
        assert words not in sent[0]


@pytest.mark.parametrize("extra, cleared", [
    ({}, True),                                                                            # a refusal: as before
    ({"retry": True, "where": "window", "attempt": 2, "attempts_max": 2, "paused": True}, True),   # the pause
    ({"retry": True, "where": "window", "attempt": 1, "attempts_max": 2, "paused": False,
      "next_at": "2026-12-18T18:15:00Z"}, False),                                   # a try: the chat is kept
])
def test_a_window_try_that_could_not_finish_does_not_clear_the_chat_at_startup(db, monkeypatch, tmp_path, extra,
                                                                                cleared):
    receipt = tmp_path / "release.json"
    receipt.write_text(json.dumps({"tag": "v1.0.0-rc10", "outcome": "rolled_back", "previous": "v1.0.0-rc9",
                                   "running": "v1.0.0-rc9", "reason": "x", "at": "2026-12-18T18:00:00Z", **extra}),
                       encoding="utf-8")
    monkeypatch.setenv(main.RELEASE_RECEIPT_ENV, str(receipt))
    calls = []
    bot = SimpleNamespace(notify=lambda text, *a, **k: calls.append(("notify", text)),
                          clear_chat=lambda: calls.append(("clear", None)))
    returned = main.announce_release(db, bot, startup=True)
    assert (("clear", None) in calls) is cleared
    if cleared:
        assert returned                       # shown at the top of the dashboard panel, as before
    else:
        assert returned is None and [kind for kind, _ in calls] == ["notify"]


def test_deploy_shows_a_waiting_tags_next_try_in_the_operators_zone_beside_utc(db, monkeypatch, tmp_path):
    from src import config, control
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    request, status = tmp_path / "deploy.request", tmp_path / "status.json"
    status.write_text(json.dumps({"Status": "v1.0.0-rc10 could not finish its release check (1 tries in a row; "
                                            "last: x); tried again after 18:15 UTC, once production is idle.",
                                  "Tag": "v1.0.0-rc10", "NextAtUtc": "2026-12-18T18:15:00.0000000Z"}), encoding="utf-8")
    monkeypatch.setenv(control.DEPLOY_REQUEST_ENV, str(request))
    monkeypatch.setenv(control.DEPLOY_STATUS_ENV, str(status))
    assert "tried again after 18:15 UTC (12:15 ABT), once production is idle" in control.request_deploy(db)
    monkeypatch.setattr(config, "TIMEZONE", "Europe/London")    # a zone without a label of the operator's: its own
    assert "18:15 UTC (18:15 GMT)" in control.request_deploy(db)


def test_no_receipt_means_no_announcement(db, monkeypatch):
    monkeypatch.delenv(main.RELEASE_RECEIPT_ENV, raising=False)
    sent = []
    main.announce_release(db, SimpleNamespace(notify=lambda *a, **k: sent.append(a)))
    assert sent == []


def test_deploy_command_leaves_a_request_for_the_deployer(db, monkeypatch, tmp_path):
    from src import control
    request, status = tmp_path / "deploy.request", tmp_path / "status.json"
    status.write_text(json.dumps({"Status": "Up to date on v1.0.0-rc10."}), encoding="utf-8")
    monkeypatch.setenv(control.DEPLOY_REQUEST_ENV, str(request))
    monkeypatch.setenv(control.DEPLOY_STATUS_ENV, str(status))
    text = control.request_deploy(db)
    assert json.loads(request.read_text(encoding="utf-8"))["at"]
    assert "requested" in text and "Up to date on v1.0.0-rc10" in text


def test_a_deploy_answered_after_the_install_says_the_release_is_running(db, monkeypatch, tmp_path):
    # Operator, 2026-10-25: a /deploy tapped during the rc43 install was answered by the new daemon with
    # "Last deployer status: Installing v1.0.0-rc43" although rc43 was already running.
    from src import control, release_info
    request, status = tmp_path / "deploy.request", tmp_path / "status.json"
    status.write_text(json.dumps({"Status": "Installing v1.0.0-rc43 (was v1.0.0-rc41).", "Tag": "v1.0.0-rc43"}), encoding="utf-8")
    monkeypatch.setenv(control.DEPLOY_REQUEST_ENV, str(request))
    monkeypatch.setenv(control.DEPLOY_STATUS_ENV, str(status))
    monkeypatch.setattr(release_info, "release_label", lambda: "v1.0.0-rc43")
    text = control.request_deploy(db)
    assert "v1.0.0-rc43 is installed and running" in text and "Installing" not in text
    monkeypatch.setattr(release_info, "release_label", lambda: "v1.0.0-rc41")   # still installing: the status as it is
    assert "Last deployer status: Installing v1.0.0-rc43" in control.request_deploy(db)


def test_deploy_command_installs_nothing_outside_production(db, monkeypatch):
    from src import control
    monkeypatch.delenv(control.DEPLOY_REQUEST_ENV, raising=False)
    assert "production only" in control.request_deploy(db)
