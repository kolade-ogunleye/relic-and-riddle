"""QF-215: a filed safety finding and a confirmed unsafe approval stay reachable: the dashboard opens the run's
finding, every run status in History shows its card checks and the findings themselves, and an approval the operator
gave on a version its release gate blocked is a Needs-you item and leads the digest and Improvements, however many
other classes are more frequent."""

import html
import json

import pytest

from src import card_ledger, config, improve, notifications
from src.control import dashboard_text_and_buttons, make_command_handler

BLOCKED = {"status": "fail", "dry_run": True, "checks": [
    {"name": "visual_checks", "status": "fail", "detail": [{"issue": "Beat 2: caption clipped"}]}]}


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr("src.free_llm.ready", lambda: False)
    improve._buffer.clear()
    yield
    improve._buffer.clear()


def _callbacks(buttons):
    return [b["callback_data"] for row in buttons for b in row]


def _run(db, tmp_path, run_id, status, video=True):
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    d = tmp_path / run_id
    d.mkdir()
    db.update_run(run_id, status, **({"master_video_path": str(d / "m.mp4")} if video else {}))
    return d


@pytest.fixture
def finalize(db, monkeypatch):
    """The coordinator's own finalization (main.PipelineCoordinator._collect_findings) with the real bot in the clean
    chat, its Telegram API calls recorded."""
    from types import SimpleNamespace

    import main
    from src.telegram_bot import TelegramApprovalBot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    calls = []
    monkeypatch.setattr(bot, "_api", lambda method, **kw: calls.append((method, kw)) or {"message_id": 70})
    coord = SimpleNamespace(db=db, telegram_bot=bot)
    coord._alert = lambda text, buttons=None, group=None, **item: main.PipelineCoordinator._alert(
        coord, text, buttons, group, **item)

    def run(run_id, run_dir):
        main.PipelineCoordinator._collect_findings(coord, run_id, run_dir, db.get_run(run_id)["topic_id"])
    run.calls = calls
    return run


def _unsafe_approval(db, tmp_path, finalize, run_id="run_47", approved=True):
    """The review card offered Approve while the release gate blocked the version, and the operator approved it."""
    d = _run(db, tmp_path, run_id, "simulated")
    (d / "release_report.json").write_text(json.dumps(BLOCKED), encoding="utf-8")
    card_ledger.record(run_id, "review", "🎬 review", [[{"text": "Approve", "callback_data": "approve:1"}]], 6)
    db.record_approval(run_id, db.get_run(run_id)["topic_id"])
    if approved:
        db.update_approval_decision(run_id, "approved", "operator")
    improve.begin_attempt(db, run_id)
    finalize(run_id, d)
    return d


def _frequent_classes(db, tmp_path):
    """Six classes filed more often than the one safety finding, in other runs."""
    for i in range(3):
        _run(db, tmp_path, f"run_f{i}", "simulated")
        for klass in ("script.length", "script.facts", "video.timing", "video.captions", "script.trope",
                      "ui.cut_short"):
            improve.record(db, klass, f"{klass} {i}", "qa", run_id=f"run_f{i}")


def test_the_dashboard_opens_the_runs_card_check_finding(db, tmp_path, finalize):
    _frequent_classes(db, tmp_path)
    _unsafe_approval(db, tmp_path, finalize)
    key = db.run_key("run_47")
    text, buttons = dashboard_text_and_buttons(db, None, assets_dir=tmp_path)
    button = next(b for row in buttons for b in row if b["callback_data"] == f"chist:{key}")
    assert button["text"] == f"🔎 Card checks #{key}" and len(button["text"]) <= 28
    page, _ = make_command_handler(db, lambda: None, lambda: "")("chist", key)
    assert "Approve offered on a version its release gate blocked" in page
    assert "visual_checks" in page                                       # the finding itself, not only a count


def test_every_run_status_shows_its_card_checks_and_findings(db, tmp_path):
    h = make_command_handler(db, lambda: None, lambda: "")
    for run_id, status in (("run_failed", "failed"), ("run_rejected", "rejected"), ("run_sim", "simulated")):
        d = _run(db, tmp_path, run_id, status)
        card_ledger.record(run_id, "failure", "❌ failed (by -)")
        improve.begin_attempt(db, run_id)
        improve.collect_run(db, run_id, d, outcome="failed")
        page = html.unescape(h("chist", db.run_key(run_id))[0])
        assert "card checks: 1 finding" in page, run_id
        assert "A placeholder where a name should be" in page and "'by -'" in page, run_id
    listing, _ = h("chistory", "")
    assert listing.count("card checks: 1 finding") == 3


def test_a_confirmed_unsafe_approval_reaches_needs_you_the_digest_and_improvements(db, tmp_path, finalize):
    _frequent_classes(db, tmp_path)
    _unsafe_approval(db, tmp_path, finalize)
    key = db.run_key("run_47")
    item = notifications.open_item(db, "unsafe:run_47")
    assert item and item["section"] == notifications.NEEDS and item["run_id"] == "run_47"
    assert {"text": "Details", "callback_data": f"chist:{key}"} in item["actions"]
    digest = improve.digest_text(db)
    assert f"#{key}" in digest and digest.index("Safety") < digest.index("Most frequent")
    improve_text, improve_buttons = improve.improve_text(db)
    assert "Approve offered on a version its release gate blocked" in improve_text
    assert f"chist:{key}" in _callbacks(improve_buttons)
    from src import control
    control.record_weekly_digest(db, digest)
    _, panel = make_command_handler(db, lambda: None, lambda: "")("cdigest", "")
    assert f"chist:{key}" in _callbacks(panel) and panel[-1][0]["callback_data"] == "cdash:"
    # finalized again after the operator dismissed it: the item is not raised a second time
    notifications.close(db, item["id"])
    finalize("run_47", tmp_path / "run_47")
    assert not notifications.has_open(db, "unsafe:run_47")


def test_a_safety_finding_without_an_approval_is_not_a_needs_you_item_but_leads_the_digest(db, tmp_path, finalize):
    _frequent_classes(db, tmp_path)
    _unsafe_approval(db, tmp_path, finalize, "run_48", approved=False)
    assert not notifications.has_key(db, "unsafe:run_48")
    digest = improve.digest_text(db)
    assert f"#{db.run_key('run_48')}" in digest and "not approved" in digest
