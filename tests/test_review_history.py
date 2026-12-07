"""📚 Review history (operator, 2026-10-24): past blocked reviews with their reasons, to address whenever it
suits; past approved reviews with their self-audit and audience numbers, to see what did well. Built from
the runs' own records, nothing new is stored."""

import html
import json

from src import config
from src.control import HOME, make_command_handler, review_history


def _three_runs(db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    topics = [t["id"] for t in db.list_all_topics()][:3]
    for run_id, topic in zip(("run_a", "run_b", "run_c"), topics):
        db.create_run(run_id, topic)
        (tmp_path / run_id).mkdir()
    db.update_run("run_a", "rejected", master_video_path=str(tmp_path / "run_a" / "m.mp4"))
    db.set_setting("decision_reason:run_a", json.dumps({"reason": "pictures", "text": "wrong temple on beat 5"}))
    db.update_run("run_b", "failed", error="release gate", master_video_path=str(tmp_path / "run_b" / "m.mp4"))
    (tmp_path / "run_b" / "verified_script.json").write_text("{}", encoding="utf-8")  # it passed the fact check
    (tmp_path / "run_b" / "checkpoints.json").write_text(json.dumps({"script": {}}), encoding="utf-8")
    (tmp_path / "run_b" / "release_report.json").write_text(json.dumps({"checks": [
        {"name": "visual_checks", "status": "fail", "detail": [{"issue": "beat 2: caption clipped at the edge", "severity": "major"}]}]}),
        encoding="utf-8")
    db.update_run("run_c", "simulated", master_video_path=str(tmp_path / "run_c" / "m.mp4"))
    (tmp_path / "run_c" / "m.mp4").write_bytes(b"master")   # Post for real reads the master and its own report
    (tmp_path / "run_c" / "release_report.json").write_text(json.dumps({"checks": [
        {"name": "visual_checks", "status": "pass"}]}), encoding="utf-8")
    return topics


def test_history_lists_blocked_runs_with_their_reasons_and_approved_runs_with_their_audit(db, tmp_path, monkeypatch):
    _three_runs(db, tmp_path, monkeypatch)
    text, buttons = review_history(db)
    blocked, approved = text.split("✅ <b>Approved</b>")
    assert "your reason: pictures · wrong temple on beat 5" in blocked                 # the operator's own reason
    assert "visual_checks: beat 2: caption clipped at the edge" in blocked     # the release gate's line
    # QF-208: a run whose card checks were never stored says so, never "clean"
    assert html.escape(db.run_label("run_c")) in approved and "card checks: not recorded" in approved
    # One numbered list across both sections, a number button each (operator, 2026-10-25); Make again is on a
    # run's own screen, where what it does is said
    assert "1. " in blocked and "3. " in approved and "can be made again" in blocked
    assert buttons == [[{"text": "1", "callback_data": f"chist:{db.run_key('run_b')}"},
                        {"text": "2", "callback_data": f"chist:{db.run_key('run_a')}"},
                        {"text": "3", "callback_data": f"chist:{db.run_key('run_c')}"}]]


def test_the_reviews_panel_offers_the_history_whether_or_not_anything_waits(db, tmp_path, monkeypatch):
    h = make_command_handler(db, lambda: None, lambda: "")
    text, buttons = h("creviews", "")                                          # an empty history still opens
    assert text == "No reviews are waiting." and buttons[0][0]["callback_data"] == "chistory:"
    _three_runs(db, tmp_path, monkeypatch)
    text, buttons = h("creviews", "")                                          # the simulated run is a post candidate
    assert "Post candidates" in text and "chistory:" in [b["callback_data"] for row in buttons for b in row]
    text, buttons = h("chistory", "")
    assert text.startswith("📚 <b>Review history</b>") and buttons[-1] == [HOME]      # ← Reviews comes with the nav row


def test_details_of_a_blocked_run_name_every_reason_and_the_run_id(db, tmp_path, monkeypatch):
    _three_runs(db, tmp_path, monkeypatch)
    h = make_command_handler(db, lambda: None, lambda: "")
    text, buttons = h("chist", db.run_key("run_b"))
    assert "Why it was blocked" in text and "visual_checks: beat 2: caption clipped at the edge" in text
    assert "<code>run_b</code>" in text and buttons[0][0] == {"text": "🔁 Make again", "callback_data": f"rerender:{db.run_key('run_b')}"}
    assert "Make again</b>: it resumes where it stopped" in text                  # what it does, said where it is offered
    text, _ = h("chist", db.run_key("run_c"))
    assert "How it did" in text and "card checks: not recorded" in text and "no numbers yet" in text
