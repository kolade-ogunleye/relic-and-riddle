""""Back online … It stopped without a clean shutdown" after a managed restart (2026-12-19).

Root cause: both managed stops end the worker tree with taskkill /F (scripts/windows_runtime.ps1's launcher on
logs/runtime-<Environment>.stop; deployment/windows/runtime/Start-ContentVmWorkload.ps1 on its stop file or a release
hold), so the bot's clean-stop record (layout_repost.stopping, written only on SIGINT/SystemExit) is never written and
the next start took the managed stop for a crash. Now the launcher leaves a stop receipt that the next start reads
once (layout_repost.managed_stop)."""
import json
import re
from pathlib import Path

import pytest

from src import config, notifications
from src.layout_repost import MANAGED_STOP_FILE, managed_stop, managed_stop_receipt
from tests.test_ui01f_repost import make_bot

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    """tests/test_ui01f_repost.py's layout settings."""
    from src import telegram_bot
    for name, value in (("TELEGRAM_CLEAN_CHAT", True), ("PUSH_ALERT_SECONDS", 8.0), ("REVIEW_UNDO_MINUTES", 10.0),
                        ("REVIEW_APPROVE_UNDO_LEAD_MINUTES", 15.0), ("LAYOUT_REPOST_IDLE_HOURS", 30.0),
                        ("LAYOUT_REPOST_FORCE_HOURS", 40.0), ("LAYOUT_IDLE_MINUTES", 10.0)):
        monkeypatch.setattr(config, name, value, raising=False)
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})


def _service(db):
    return next(i for i in notifications.open_items(db) if i["dedupe_key"] == "service-state")


def _receipt(at: float) -> Path:
    path = managed_stop_receipt()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at_unix": at, "by": "windows_runtime.ps1 -Action Stop"}), encoding="utf-8")
    return path


def test_a_managed_restart_says_back_online_without_the_unclean_shutdown_warning(db, monkeypatch):
    bot, _chat = make_bot(db, monkeypatch)
    clock = [bot.layout.clock()]
    monkeypatch.setattr(bot.layout, "clock", lambda: clock[0])
    last_poll = clock[0]                     # the worker polled, then Stop's taskkill /F ended it (no stopping())
    path = _receipt(last_poll + 45)          # written by the launcher once the worker was gone
    clock[0] += 40 * 60                      # started again 40 minutes later
    bot.layout.repost.back(last_poll)
    item = _service(db)
    assert item["title"] == "Back online" and item["section"] == "info"
    assert "without a clean shutdown" not in item["body"] and item["body"].startswith("Was down 40 min")
    assert not path.exists()                 # read once


def test_without_a_receipt_a_kill_is_still_an_unclean_outage(db, monkeypatch):
    bot, _chat = make_bot(db, monkeypatch)
    clock = [bot.layout.clock()]
    monkeypatch.setattr(bot.layout, "clock", lambda: clock[0])
    last_poll = clock[0]
    clock[0] += 40 * 60
    bot.layout.repost.back(last_poll)
    item = _service(db)
    assert item["section"] == "needs" and "without a clean shutdown" in item["body"]


@pytest.mark.parametrize("offset", [-3600, +3600])
def test_a_receipt_from_another_stop_is_not_taken_for_this_one(db, monkeypatch, offset):
    """A receipt of an earlier stop (before the last poll) or a later one (a crash, then a Stop of nothing) is
    no evidence for this stop: the outage is said as unclean, and the receipt is removed."""
    bot, _chat = make_bot(db, monkeypatch)
    clock = [bot.layout.clock()]
    monkeypatch.setattr(bot.layout, "clock", lambda: clock[0])
    last_poll = clock[0]
    path = _receipt(last_poll + offset)
    clock[0] += 2 * 3600
    bot.layout.repost.back(last_poll)
    assert "without a clean shutdown" in _service(db)["body"] and not path.exists()


def test_an_unreadable_receipt_is_no_managed_stop(monkeypatch, tmp_path):
    path = tmp_path / "receipt.json"
    monkeypatch.setenv("RELIC_STOP_RECEIPT", str(path))
    path.write_bytes(b"\xef\xbb\xbf{ broken")
    assert managed_stop(1000.0, 2000.0) is False and not path.exists()
    path.write_bytes(b'\xef\xbb\xbf{"at_unix":1030,"by":"stop"}')   # Windows PowerShell may write a BOM
    assert managed_stop(1000.0, 2000.0) is True
    assert managed_stop(1000.0, 2000.0) is False                        # once
    monkeypatch.delenv("RELIC_STOP_RECEIPT")
    assert managed_stop_receipt() == Path(config.LOG_DIR) / MANAGED_STOP_FILE


def test_both_managed_stops_write_the_receipt_the_app_reads():
    dev = (ROOT / "scripts/windows_runtime.ps1").read_text(encoding="utf-8")
    stop = dev[dev.index("if ($Action -eq 'Stop')"):]
    assert "$wasRunning = $task.State -eq 4" in stop and "logs/managed-stop.json" in stop
    assert stop.index("'requested' | Set-Content") < stop.index("managed-stop.json")   # after the stop, not before
    assert MANAGED_STOP_FILE == "managed-stop.json"
    prod = (ROOT / "deployment/windows/runtime/Start-ContentVmWorkload.ps1").read_text(encoding="utf-8")
    assert re.search(r"\$env:RELIC_STOP_RECEIPT = Join-Path \$logs 'managed-stop.json'", prod)
    kill = prod.index("taskkill.exe")
    write = prod.index("[IO.File]::WriteAllText($env:RELIC_STOP_RECEIPT")
    assert kill < write < prod.index("if ($stopRequested) { exit 0 }")
    assert "at_unix = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()" in dev and \
        "at_unix = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()" in prod
