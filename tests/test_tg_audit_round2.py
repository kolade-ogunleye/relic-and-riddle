"""Review TG-AUDIT round 2: a review whose acting raises after its decision is still finalized (F1); each attempt keeps
its own card-check findings (F2); the dashboard's card-check button opens a stored attempt's finding and a finding
filed before attempts were stored shows as such (F3); the unsafe-approval advice names buttons that exist (F4)."""

import html
import json
from types import SimpleNamespace

import pytest

from src import card_ledger, config, improve, notifications
from src.control import dashboard_text_and_buttons, make_command_handler

BLOCKED = {"status": "fail", "dry_run": True, "checks": [
    {"name": "visual_checks", "status": "fail", "detail": [{"issue": "Beat 2: caption clipped"}]}]}
PLACEHOLDER = "🎬 <b>APPROVAL RECORDED</b> (by -)"


@pytest.fixture
def coord(db, tmp_path, monkeypatch):
    """A coordinator with the real finalization and the real bot in the clean chat (its Telegram API recorded)."""
    import main
    from src.telegram_bot import TelegramApprovalBot
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr("src.free_llm.ready", lambda: False)
    improve._buffer.clear()
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    monkeypatch.setattr(bot, "_api", lambda method, **kw: {"message_id": 70})
    c = SimpleNamespace(db=db, telegram_bot=bot)
    c._alert = lambda text, buttons=None, group=None, **item: main.PipelineCoordinator._alert(c, text, buttons, group,
                                                                                              **item)
    c._collect_findings = lambda *a, **k: main.PipelineCoordinator._collect_findings(c, *a, **k)
    yield c
    improve._buffer.clear()


def _run(db, tmp_path, run_id, status="pending_approval"):
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    d = tmp_path / run_id
    d.mkdir()
    db.update_run(run_id, status, master_video_path=str(d / "m.mp4"))
    return d


def _callbacks(buttons):
    return [b["callback_data"] for row in buttons for b in row]


@pytest.mark.parametrize("failure", [ValueError("Release blocked: visual_checks: Beat 2"),
                                     RuntimeError("Upload-Post answered 502")])
def test_a_decision_whose_acting_raises_is_finalized_and_its_unsafe_approval_raised(db, tmp_path, coord, monkeypatch,
                                                                                    failure):
    import main
    d = _run(db, tmp_path, "run_47")
    (d / "release_report.json").write_text(json.dumps(BLOCKED), encoding="utf-8")
    improve.begin_attempt(db, "run_47")
    coord._collect_findings("run_47", d, db.get_run("run_47")["topic_id"], outcome="finished")   # the worker's end
    db.record_approval("run_47", db.get_run("run_47")["topic_id"])

    # The daemon's wait: Approve on the blocked card, acting fails.
    def wait_and_act(self, run_id, dry_run, resend, on_decided=None):
        card_ledger.record(run_id, "review", "🎬 review", [[{"text": "Approve", "callback_data": "approve:1"}]], 6)
        db.update_approval_decision(run_id, "approved", "operator")
        card_ledger.record(run_id, "decision", PLACEHOLDER)
        raise failure
    monkeypatch.setattr(main.PipelineCoordinator, "_request_approval", wait_and_act)
    with pytest.raises(type(failure)):
        main.PipelineCoordinator.request_approval(coord, "run_47", resend=False)
    with db._conn() as conn:
        assert conn.execute("SELECT late_at FROM audit_runs WHERE run_id = 'run_47'").fetchone()[0]
        classes = {r[0] for r in conn.execute("SELECT klass FROM findings WHERE run_id = 'run_47'")}
    assert {"ui.approve_on_blocked", "ui.placeholder_name"} <= classes
    item = notifications.open_item(db, "unsafe:run_47")
    key = db.run_key("run_47")
    assert item and item["section"] == notifications.NEEDS
    assert item["actions"] == [{"text": "🗓️ Posting", "callback_data": f"cpost:{key}"},
                               {"text": "Details", "callback_data": f"chist:{key}"}]
    assert "🗓️ Posting shows what was booked or posted" in html.unescape(item["body"])
    h = make_command_handler(db, lambda: None, lambda: "")
    assert h("cpost", key)[0] and "Approve offered on a version its release gate blocked" in h("chist", key)[0]
    digest = improve.digest_text(db)
    assert f"🗓️ Posting #{key}" in digest and f"⛔ Card check #{key}" in digest
    from src import control
    control.record_weekly_digest(db, digest)
    _, panel = h("cdigest", "")
    assert {f"chist:{key}", f"cpost:{key}"} <= set(_callbacks(panel))


def test_a_second_attempt_that_finds_the_same_problem_says_one_finding(db, tmp_path, coord):
    d = _run(db, tmp_path, "run_r", "simulated")
    card_ledger.record("run_r", "decision", PLACEHOLDER)
    for outcome in ("failed", "finished"):                     # the first render, then the resume: the same card
        improve.begin_attempt(db, "run_r")
        coord._collect_findings("run_r", d, db.get_run("run_r")["topic_id"], outcome=outcome)
    a = improve.audit_assessment(db, "run_r")
    assert (a["attempt"], a["state"], a["findings"]) == (2, improve.FOUND, 1)
    key = db.run_key("run_r")
    page = html.unescape(make_command_handler(db, lambda: None, lambda: "")("chist", key)[0])
    assert "card checks: 1 finding" in page and "A placeholder where a name should be: A decision card says" in page
    assert "0 findings" not in page
    _, buttons = dashboard_text_and_buttons(db, None, assets_dir=tmp_path)
    assert f"chist:{key}" in _callbacks(buttons)


def test_the_dashboard_opens_a_stored_attempts_finding_and_a_legacy_finding_shows_as_such(db, tmp_path, coord):
    d = _run(db, tmp_path, "run_new", "simulated")
    card_ledger.record("run_new", "decision", PLACEHOLDER)
    improve.begin_attempt(db, "run_new")
    coord._collect_findings("run_new", d, db.get_run("run_new")["topic_id"], outcome="finished")
    _run(db, tmp_path, "run_legacy", "simulated")             # filed later, before attempts were stored
    improve.record(db, "ui.estimate", "The first progress card promised ~79 min; the run took 20 min", "self_audit",
                   run_id="run_legacy")
    _, buttons = dashboard_text_and_buttons(db, None, assets_dir=tmp_path)
    focus = [b for row in buttons for b in row if b["callback_data"].startswith("chist:")]
    key = db.run_key("run_new")
    assert focus == [{"text": f"🔎 Card checks #{key}", "callback_data": f"chist:{key}"}]
    page = html.unescape(make_command_handler(db, lambda: None, lambda: "")("chist", db.run_key("run_legacy"))[0])
    assert "card checks: not recorded" in page
    assert "1 card finding filed before checks were stored:" in page and "promised ~79 min" in page
