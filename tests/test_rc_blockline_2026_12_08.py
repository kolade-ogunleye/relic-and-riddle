"""rc-blockline (U-17): a blocked review says which check blocks it, lists that check first, and its blocked button
opens the blocking checks.

Run #52 on device (2026-12-08): "⛔ Can't be approved yet · 1 check blocks it", then "Notes to check · 11" that opened
with two advisory notes (voice rights, music Content ID); the one blocking finding (Video check) came third, unmarked,
and the only blocked control was a disabled "Blocked by a check" that did nothing. The tests read that run's own
release report (tests/fixtures/rc_blockline/release_report.json, its local paths made relative) on the real
development run's payload (tests/fixtures/ui02_review_v2), whose ten notes are the advisory notes."""
import copy
import json
from pathlib import Path

from test_ui01e_review_panel import a_review, answers, caption, deliver, labels, make_bot, rows, tap
from test_ui01e_review_panel import clean_chat as clean_chat   # the clean chat (autouse there)

RUN52 = Path(__file__).resolve().parent / "fixtures" / "rc_blockline" / "release_report.json"


def _report(blocking=()):
    """Run #52's report; `blocking` names further checks turned to fail (with a finding of their own)."""
    report = json.loads(RUN52.read_text(encoding="utf-8"))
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
    mid = deliver(bot, db, root, payload, run_id)
    return bot, fake, mid


def _notes(text):
    """The Summary's note lines, in order."""
    quote = text.split("<blockquote expandable>", 1)[1].split("</blockquote>", 1)[0]
    return quote.split("\n")[1:]


def _visible(text):
    from src.review_panel import visible_len
    return visible_len(text)


def test_one_blocker_is_named_in_the_lede_and_leads_the_notes_marked(db, tmp_path, monkeypatch):
    from src.review_panel import ROOM
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report())
    text = caption(fake, mid)
    assert "⛔ <b>Can't be approved yet</b> · blocked by: Video check\n" in text
    notes = _notes(text)
    assert notes[0].startswith("⛔ Video check: beat 2, 0:04-0:08 (major): The map scale")
    assert all(not n.startswith("⛔") for n in notes[1:])                 # no advisory note is marked as blocking
    assert any(n.startswith("• Voice rights: ") for n in notes)           # ... and still follow
    assert _visible(text) <= ROOM


def test_three_or_more_blockers_are_named_up_to_three_and_each_leads_the_notes(db, tmp_path, monkeypatch):
    from src.release import plain_check
    from src.review_panel import ROOM
    extra = ("caption_length", "loudness", "provenance", "font_rights")
    report = _report(extra)
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report)
    text = caption(fake, mid)
    names = [plain_check(c["name"]) for c in report["checks"] if c["status"] == "fail"]
    assert len(names) == 5 and names[-1] == "Video check"
    assert f"· blocked by: {', '.join(names[:3])} and 2 more\n" in text
    notes = _notes(text)
    marked = [n for n in notes if n.startswith("⛔ ")]
    assert notes[:len(marked)] == marked                                  # every blocking note before any advisory one
    assert [m[2:].split(":", 1)[0] for m in marked] == names[:len(marked)]
    assert "Video check" in "".join(marked) or "blocking" in notes[-1]
    assert _visible(text) <= ROOM


def test_a_blocker_behind_many_advisory_notes_is_still_shown(db, tmp_path, monkeypatch):
    """Run #52's blocking finding was the third of eleven notes and the card showed two; with every advisory note
    long, the blocker still shows, and a finding longer than the room left is cut, never hidden."""
    from src.review_panel import ROOM
    long = {k: f"{k.replace('_', ' ')}: " + "an advisory sentence that runs long and says little. " * 6
            for k in ("topic_origin_note", "fact_sheet_note", "music_note", "source_note", "scene_plan_note",
                      "graphics_note", "footage_note", "beat_image_note", "motion_note")}
    report = _report()
    finding = next(c for c in report["checks"] if c["name"] == "visual_checks")["detail"][0]
    finding["issue"] = finding["issue"] + " The same scale bar repeats later in the beat with the same error. " * 12
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report, payload_notes=long)
    text = caption(fake, mid)
    notes = _notes(text)
    assert notes[0].startswith("⛔ Video check: beat 2, 0:04-0:08 (major): The map scale") and notes[0].endswith("…")
    assert notes[1].startswith("• ⚠️ Voice: ")          # QF-127's voice flag keeps its room after the blocking note
    assert notes[-1].startswith("…and ") and "blocking" not in notes[-1]
    assert _visible(text) <= ROOM


def test_why_its_blocked_opens_the_blocking_checks_with_what_to_do_and_approve_stays_off(db, tmp_path, monkeypatch):
    from src.review_panel import ROOM
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report())
    first = rows(fake, mid)[0]
    assert [b["text"] for b in first] == ["⛔ Why it's blocked"] and not first[0].get("disabled")
    assert len(first[0]["text"]) <= 28
    assert not any(b["callback_data"].startswith("rva:") for row in rows(fake, mid) for b in row)
    tap(bot, f"rvb:{db.run_key('run52')}", mid)
    text = caption(fake, mid)
    assert "Checks" in text.split("\n", 1)[0]                              # the Checks tab, its first page
    body = text.split("\n\n", 1)[1]
    assert body.startswith("⛔ <b>Blocked</b> · 1 check\n• Video check: beat 2, 0:04-0:08 (major): The map scale")
    assert "<b>What you can do</b>" in body
    assert "• Video check: in the video itself. Regenerate makes a new render, checked again." in body
    assert "• Edit text, Regenerate or Reject below. Approve stays off while a check blocks." in body
    assert body.index("What you can do") < body.index("Open, not blocking")
    assert answers(fake)[-1] == "A check blocks this version: Video check. Below: why, and what you can do."
    assert labels(fake, mid)[-1] == ["Edit text", "Regenerate", "Reject"]
    assert not any(b["callback_data"].startswith("rva:") for row in rows(fake, mid) for b in row)
    assert _visible(text) <= ROOM + 40
    assert tap(bot, f"rva:{db.run_key('run52')}", mid) is None
    assert (db.get_approval("run52") or {})["decision"] == "pending"
    tap(bot, f"rve:{db.run_key('run52')}", mid)                            # Edit text from Checks: its prompt
    assert "Edit the post text" in caption(fake, mid)


def test_a_text_check_blocking_says_edit_text_changes_it(db, tmp_path, monkeypatch):
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report(("caption_length",)))
    tap(bot, f"rvb:{db.run_key('run52')}", mid)
    body = caption(fake, mid)
    assert "• Caption length: in the post's words. Edit text changes them." in body
    assert "• Video check: in the video itself." in body


def test_overflow_names_three_counts_the_rest_and_keeps_within_room(db, tmp_path, monkeypatch):
    """Every check blocking, every note long: the face stays within ROOM, the lede names three, the first blocking
    note shows and the rest are counted with how many of them block."""
    from src.review_panel import ROOM
    report = _report()
    for check in report["checks"]:
        check["status"] = "fail"
        check["detail"] = f"{check['name']} finding: " + "the recorded value is outside its limit. " * 4
    long = {k: "An advisory sentence that runs long and says little. " * 6
            for k in ("topic_origin_note", "fact_sheet_note", "music_note", "source_note")}
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report, payload_notes=long)
    text = caption(fake, mid)
    from src.release import plain_check
    names = list(dict.fromkeys(plain_check(c["name"]) for c in report["checks"]))
    lede = next(line for line in text.split("\n") if line.startswith("⛔ <b>Can't be approved yet</b>"))
    assert lede.endswith(f" · blocked by: {', '.join(names[:3])} and {len(names) - 3} more")
    n = len(report["checks"])                                              # one finding each
    notes = _notes(text)
    assert notes[0].startswith("⛔ ")
    more = notes[-1]
    assert more.startswith("…and ") and "blocking): Checks lists them all." in more
    shown_blocking = sum(1 for x in notes if x.startswith("⛔ "))
    assert f"({n - shown_blocking} blocking)" in more
    assert _visible(text) <= ROOM


def test_the_rich_card_lede_names_the_blocker(db, tmp_path, monkeypatch):
    from test_ui02_receipt_and_v2_card import fixture_run, offline_bot

    from src import config, release
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True)
    bot, _ = offline_bot(db, monkeypatch)
    root, payload, _ = fixture_run(db, tmp_path, monkeypatch)
    report = _report()
    (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(release, "write_release_report", lambda run, dry_run=False: copy.deepcopy(report))
    db.set_setting("run_mode:" + root.name, "dry_run")
    plan = bot._v2_review_plan(root.name, payload, report, root)
    assert plan["blocked"]
    lede = plan["blocks"][1]["text"]
    assert lede[0] == "⛔ " and lede[2] == " · blocked by: Video check"
