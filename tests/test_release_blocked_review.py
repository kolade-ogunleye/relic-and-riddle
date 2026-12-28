"""A version the release gate blocks says why on its review card and is not offered for approval; the
timing finding that blocked one is repaired by re-planning before review; decision and failure texts
name what happened in full (production, 2026-10-24: Approve led to "Release blocked (visual_checks)",
the stamp read "(by -)" and the proposal's examples were cut mid-word). The timing finding itself is a note since
2026-12-08 (decommission): never re-planned."""

import json

from PIL import Image

from src.telegram_bot import TelegramApprovalBot
from src.telegram_state import initialize, put, review_fingerprint

DESYNC = {"type": "temporal_desync", "severity": "minor", "scene_index": 1,
          "issue": "Beat 2: the graphic graphic_map.mp4 is on screen 2.4 s after the narration names it (allowed: 1.2 s)",
          "asset": "C:/run/graphics/graphic_map.mp4"}


def _report(visual_status="fail"):
    return {"status": visual_status, "checks": [
        {"name": "duration", "status": "pass", "detail": "Measured 46.567s; expected 42.0-58.0s."},
        {"name": "visual_checks", "status": visual_status, "detail": [DESYNC] if visual_status != "pass" else []},
    ]}


def _review(db, tmp_path):
    initialize(db)
    topic = db.list_all_topics()[0]["id"]
    (tmp_path / "master.mp4").write_bytes(b"offline review video")
    Image.new("RGB", (20, 20)).save(tmp_path / "thumbnail_cover.jpg")
    db.create_run("review", topic)
    db.update_run("review", "pending_approval", script_payload={"caption": "Original", "title": "T"},
                  master_video_path=tmp_path / "master.mp4")
    db.record_approval("review", topic, None)
    put(db, "review-media", "review", review_fingerprint(db, "review"))


def _bot(db, monkeypatch):
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    calls = []
    monkeypatch.setattr(bot, "_api", lambda method, **kw: calls.append((method, kw.get("data", {}))) or {"message_id": 300})
    return bot, calls


def _card(calls):
    data = [d for m, d in calls if m == "sendMessage"][-1]
    buttons = [b["callback_data"] for row in json.loads(data["reply_markup"])["inline_keyboard"] for b in row]
    return data["text"], buttons


def test_require_release_names_what_was_found(monkeypatch):
    import pytest

    from src import release
    monkeypatch.setattr(release, "write_release_report", lambda run, dry_run=False: _report())
    with pytest.raises(ValueError) as err:
        release.require_release({}, dry_run=True)
    # r5 item 6: the graphic by its name, never its file ("the graphic graphic_map.mp4" was the file)
    assert str(err.value) == "Release blocked: visual_checks: " + DESYNC["issue"].replace(
        "the graphic graphic_map.mp4", "the map graphic")
    monkeypatch.setattr(release, "write_release_report", lambda run, dry_run=False: _report("pass"))
    assert release.require_release({}, dry_run=True)["status"] == "pass"


def test_timing_finding_is_not_sent_back_to_the_planner():
    from src.video_qa import audit_scene_feedback
    assert audit_scene_feedback({"issues": [DESYNC]}) == ""


def test_failure_card_folds_the_whole_reason(db, tmp_path, monkeypatch):
    _review(db, tmp_path)
    bot, calls = _bot(db, monkeypatch)
    reason = "Release blocked: visual_checks: " + DESYNC["issue"] + " " + "detail " * 120
    bot.finish_progress_card(5, "T", "review", success=False, error=reason)
    text = [d["text"] for m, d in calls if m == "editMessageText"][-1]
    assert "<blockquote expandable>Release blocked: visual_checks: Beat 2" in text and "detail detail" in text


def test_proposal_examples_are_whole_and_folded():
    from src.improve import card
    long = "The script writer made 3 attempts and each failed its checks (last: Narration runs 35.8s when spoken " \
           "(minimum 42s); add about 18 words) " + "x" * 150 + " END"
    text, _ = card({"id": "imp_1", "title": "Recurring failure", "tier": "prompt",   # rc102: a rule's card alone
                    "change": {"rule": "Never end early."}, "evidence": {"examples": [long]}})
    assert "<blockquote expandable>• " in text and text.count("END") == 1
