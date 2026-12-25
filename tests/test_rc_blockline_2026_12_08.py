"""A blocked review says which checks block it, before everything else it says about its checks (rc-blockline, U-17; on the
card of rc93).

Run #52 on device (2026-12-08): "Can't be approved yet · 1 check blocks it", then eleven notes in which the one that
blocked came third, unmarked, and a button that did nothing. The tests read that run's own release report
(tests/fixtures/rc_blockline/release_report.json, its local paths made relative) on the real development run's payload
(tests/fixtures/ui02_review_v2), whose ten notes are the advisory notes."""
import json
from pathlib import Path

from test_ui01e_review_panel import a_review, approve_of, caption, card, deliver, make_bot, rows
from test_ui01e_review_panel import clean_chat as clean_chat  # the clean chat (autouse there)

from src import review_card
from src.release import plain_check
from src.story_retired import without_checks

RUN52 = Path(__file__).resolve().parent / "fixtures" / "rc_blockline" / "release_report.json"
RICHAT = RUN52.parent / "release_report_richat.json"


def _report(blocking=()):
    """Run #52's report; `blocking` names further checks turned to fail (with a finding of their own). An earlier
    release's: its check of the Story pictures is read no more (src/story_retired.py)."""
    report = without_checks(json.loads(RUN52.read_text(encoding="utf-8")))
    for check in report["checks"]:
        if check["name"] in blocking:
            check["status"] = "fail"
            check["detail"] = f"{check['name']} finding: the recorded value is outside its limit"
    return report


def _review(db, tmp_path, monkeypatch, report, run_id="run52", payload_notes=None):
    from src import release
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id, passing=False)
    (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    release._ui01e_reports[str(root)] = report
    if payload_notes is not None:
        payload.update(payload_notes)
        db.update_run(run_id, "pending_approval", script_payload=payload)
    db.set_setting("run_mode:" + run_id, "dry_run")   # run #52 was a development dry run: only "fail" blocks
    return bot, fake, deliver(bot, db, root, payload, run_id)


def test_one_blocker_is_said_with_its_finding_beside_the_verdict_and_first_of_the_checks(db, tmp_path, monkeypatch):
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report())
    text, shown = card(bot), caption(fake, mid)
    finding = "Video check: beat 2, 0:04-0:08 (major): The map scale"
    assert text.index("⛔ Cannot be approved yet") < text.index("Why: " + finding) < text.index("What fixes it: ")
    assert "Cannot be approved yet" in shown and "Why: Video check" in shown and not approve_of(fake, mid)
    assert [b["text"] for row in rows(fake, mid) for b in row if b.get("style") == "primary"] == ["🔄 Choose a new version"]
    checks = text[text.index("⛔ Blocks it · 1 check"):]
    assert checks.index(finding) < checks.index("⚠️ To look at, not blocking") < checks.index("• Voice rights: ")


def test_every_blocker_is_counted_named_and_listed_whole(db, tmp_path, monkeypatch):
    """However many block and however long the notes are: the card has the room for all of them, the words under the video
    name three."""
    report = _report()
    for check in report["checks"]:
        check["status"] = "fail"
        check["detail"] = f"{check['name']} finding: " + "the recorded value is outside its limit. " * 4 + "The end."
    notes = {k: "An advisory sentence that runs long and says little. " * 6
             for k in ("topic_origin_note", "fact_sheet_note", "music_note", "source_note")}
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report, payload_notes=notes)
    text, names = card(bot), list(dict.fromkeys(plain_check(c["name"]) for c in report["checks"]))
    assert f"Why: {', '.join(names[:3])} and {len(names) - 3} more." in text
    blocks = text[text.index(f"⛔ Blocks it · {len(report['checks'])} checks"):]
    assert all(f"• {name}: " in blocks for name in names) and blocks.count("The end.") >= len(report["checks"])
    assert len(caption(fake, mid)) < 700                                    # and the video stays in sight


def test_a_review_with_an_open_check_that_does_not_block_can_be_approved(db, tmp_path, monkeypatch):
    """The Richat run (1796046522, a dry run that needs review, nothing blocking)."""
    bot, fake, mid = _review(db, tmp_path, monkeypatch, json.loads(RICHAT.read_text(encoding="utf-8")), run_id="richat")
    text = card(bot)
    assert "Blocks it" not in text and "Cannot be approved" not in text and approve_of(fake, mid)
    assert "• Voice rights: no detail recorded" in text and "🎵 Music: free library track (mysterious)" in text


def test_a_measurement_check_failing_is_the_checker_not_the_video():
    """"could not be checked" is the checker failing: a new version runs it again (review round 2, F4)."""
    said = review_card.fixes([{"name": n, "status": "fail"} for n in ("picture_measurement", "audio_measurement",
                                                                        "media_measurement", "picture_freeze")])
    assert said == ["Picture, Sound, Video file: the check could not measure the video. A new version runs it again.",
                    "Frozen-picture check: in the video itself. A new version replaces it and is checked again."]
