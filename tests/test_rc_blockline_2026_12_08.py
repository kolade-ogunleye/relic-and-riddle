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

from src.story_retired import without_checks

RUN52 = Path(__file__).resolve().parent / "fixtures" / "rc_blockline" / "release_report.json"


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
    from src import config, release
    # The layouts below were measured with the operator in the audience's zone: one elsewhere (DEFAULT_TIMEZONE in
    # the real environment; r3's Windows CI) reads both times on the slot line, which leaves the notes less room
    monkeypatch.setattr(config, "TIMEZONE", config.POST_TIMEZONE)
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
    assert not any(b["callback_data"].startswith("v2.ok:") for row in rows(fake, mid) for b in row)
    tap(bot, f"rvb:{db.run_key('run52')}", mid)
    text = caption(fake, mid)
    assert "Checks" in text.split("\n", 1)[0]                              # the Checks tab, its first page
    body = text.split("\n\n", 1)[1]
    assert body.startswith("⛔ <b>Blocked</b> · 1 check\n• Video check: beat 2, 0:04-0:08 (major): The map scale")
    assert "<b>What you can do</b>" in body
    assert "• Video check: in the video itself. Regenerate makes a new render, and it is checked again." in body
    assert "• Edit text, Regenerate or Reject below. Approve stays off while a check blocks." in body
    assert body.index("What you can do") < body.index("Open, not blocking")
    assert answers(fake)[-1] == "A check blocks this version: Video check. Below: why, and what you can do."
    assert labels(fake, mid)[-1] == ["Edit text", "Regenerate", "Reject"]
    assert not any(b["callback_data"].startswith("v2.ok:") for row in rows(fake, mid) for b in row)
    assert _visible(text) <= ROOM + 40
    assert tap(bot, f"v2.ok:{db.run_key('run52')}", mid) is None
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


# ------------------------------------------------------------------------------------------------ round 2
RICHAT = RUN52.parent / "release_report_richat.json"
SIX = ("caption_length", "dimensions", "loudness", "provenance", "font_rights")   # with Video check: six blocking



def test_six_short_blockers_still_place_the_voice_flag(db, tmp_path, monkeypatch):
    """Review round 2, F1: with six blocking checks the blocking note that no longer fits (nor can be cut) is counted
    with those after it, and QF-127's voice flag is still placed (the reviewer's case: four ⛔ notes, then "…and 11 more
    (2 blocking)", and no voice flag, with 280 characters unused)."""
    from src.review_panel import ROOM
    report = _report(SIX)
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report)
    text = caption(fake, mid)
    notes = _notes(text)
    marked = [n for n in notes if n.startswith("⛔ ")]
    assert marked and notes[:len(marked)] == marked
    assert notes[len(marked)].startswith("• ⚠️ Voice: voice not commercially licensed")
    blocking = [c for c in report["checks"] if c["status"] == "fail"]
    assert len(blocking) == 6 and len(marked) < 6
    assert notes[-1].startswith("…and ") and f"({6 - len(marked)} blocking)" in notes[-1]
    assert _visible(text) <= ROOM


def test_an_unblocked_card_lays_out_its_notes_as_before(db, tmp_path, monkeypatch):
    """Review round 2, F2: the Richat run (1796046522, a dry run that needs review, nothing blocking) listed five notes
    and "…and 3 more" before rc-blockline; the wider count line is only for a card with a blocking note."""
    report = json.loads(RICHAT.read_text(encoding="utf-8"))
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report, run_id="richat")
    text = caption(fake, mid)
    assert "⚠️ <b>Needs review before a live post</b> · 1 open check" in text
    notes = _notes(text)
    assert len(notes) == 6 and all(n.startswith("• ") for n in notes[:5])
    assert notes[1] == "• Voice rights: no detail recorded"
    assert notes[4] == "• 🎵 Music: free library track (mysterious)"
    assert notes[-1] == "…and 3 more: Checks lists them all."


def test_one_checks_many_findings_count_as_one_blocking_check(db, tmp_path, monkeypatch):
    """Review round 2, F6: "(K blocking)" counts checks, as the lede ("blocked by: Video check") and Checks ("1 check")
    do, not the findings left off."""
    report = _report()
    video = next(c for c in report["checks"] if c["name"] == "visual_checks")
    first = video["detail"][0]
    video["detail"] = [first] + [{**first, "where": f"beat {b}, 0:{b * 4:02d}-0:{b * 4 + 4:02d}",
                                  "issue": f"Beat {b}'s scale bar repeats the same contradiction as beat 2, "
                                           "with 200 km shown as 60 miles on a second map overlay."}
                                 for b in range(3, 9)]
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report)
    text = caption(fake, mid)
    assert "· blocked by: Video check\n" in text
    notes = _notes(text)
    hidden = 7 - sum(1 for n in notes if n.startswith("⛔ "))
    assert hidden > 1 and "(1 blocking)" in notes[-1]


def _tap_rvb(bot, db, mid, run_id="run52"):
    tap(bot, f"rvb:{db.run_key(run_id)}", mid)


def test_why_its_blocked_on_a_version_nothing_blocks_now_says_so_and_redraws(db, tmp_path, monkeypatch):
    """Review round 2, F3: the button is not stamped; a tap after the gate cleared (the review re-sent with a passing
    report) says nothing blocks and redraws the card, never "Below: why"."""
    from src import release
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report())
    stale = next(b["callback_data"] for row in rows(fake, mid) for b in row if b["text"] == "⛔ Why it's blocked")
    report = _report()
    for check in report["checks"]:
        check["status"] = "pass"
    report["status"] = "pass"
    root = str(Path(db.get_run("run52")["master_video_path"]).parent)
    Path(root, "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    release._ui01e_reports[root] = report
    run = db.get_run("run52")
    assert bot.send_approval_request(Path(root) / "master.mp4", Path(root) / "thumbnail_cover.jpg",
                                     run["script_payload"], "run52") == mid
    assert "Approve & post · Topic 1" in [b["text"] for row in rows(fake, mid) for b in row]
    tap(bot, stale, mid)
    assert answers(fake)[-1] == "Nothing blocks this version now: the card is redrawn."
    assert "Summary" in caption(fake, mid).split("\n", 1)[0] or "Checks" not in caption(fake, mid).split("\n", 1)[0]
    assert "Approve & post · Topic 1" in [b["text"] for row in rows(fake, mid) for b in row]


def test_why_its_blocked_with_the_checks_unavailable_gives_that_holds_way_out(db, tmp_path, monkeypatch):
    """Review round 2, F3: a report replaced after delivery cannot be read as this version's (no "What you can do" to
    promise): the answer says so and names Recheck release gate, on Summary."""
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report())
    root = str(Path(db.get_run("run52")["master_video_path"]).parent)
    changed = _report(("loudness",))
    Path(root, "release_report.json").write_text(json.dumps(changed), encoding="utf-8")
    _tap_rvb(bot, db, mid)
    assert answers(fake)[-1] == ("Release checks unavailable for this version. Recheck release gate checks it "
                                 "again.")
    assert "What you can do" not in caption(fake, mid)
    assert "Recheck release gate" in [b["text"] for row in rows(fake, mid) for b in row]


def test_why_its_blocked_with_the_posting_held_opens_posts(db, tmp_path, monkeypatch):
    from src import review_evidence
    bot, fake, mid = _review(db, tmp_path, monkeypatch, _report())
    real = review_evidence.ReviewEvidence.load.__func__

    def held(cls, db_, run_id, run=None):
        evidence = real(cls, db_, run_id, run)
        evidence.posted = {"error": "The saved posting copy could not be verified. Resend this review."}
        return evidence
    monkeypatch.setattr(review_evidence.ReviewEvidence, "load", classmethod(held))
    _tap_rvb(bot, db, mid)
    assert answers(fake)[-1] == ("Posting held · post text needs attention. Posts says what; Resend for review sends "
                                 "it again.")
    assert "Posts" in caption(fake, mid).split("\n", 1)[0]
    assert "Resend for review" in [b["text"] for row in rows(fake, mid) for b in row]


def test_a_measurement_check_failing_is_the_checker_not_the_video():
    """Review round 2, F4: "could not be checked" is the checker failing; Regenerate runs it again."""
    from src.review_panel import blocked_options
    said = blocked_options([{"name": "picture_measurement", "status": "fail"},
                            {"name": "audio_measurement", "status": "fail"},
                            {"name": "media_measurement", "status": "fail"},
                            {"name": "picture_freeze", "status": "fail"}])
    assert "• Picture, Sound, Video file: the check could not measure the video. Regenerate runs it again." in said
    assert ("• Frozen-picture check: in the video itself. Regenerate makes a new render, and it is checked again."
            in said)
    assert said.count("in the video itself") == 1


def test_what_you_can_do_is_on_checks_page_one_however_long_the_findings(db, tmp_path, monkeypatch):
    """Review round 2, F5: seven long blocking findings put "What you can do" on page 3; it now follows the first
    blocking check and a line of its finding on page 1, and every finding follows whole."""
    from src.review_panel import ROOM
    report = _report(SIX + ("sync_drift",))
    for check in report["checks"]:
        if check["status"] == "fail" and check["name"] != "visual_checks":
            check["detail"] = f"{check['name']} finding: " + "the recorded value is outside its limit here. " * 5
    bot, fake, mid = _review(db, tmp_path, monkeypatch, report)
    _tap_rvb(bot, db, mid)
    page = caption(fake, mid)
    assert "Checks 1/" in page.split("\n", 1)[0]
    body = page.split("\n\n", 1)[1]
    assert body.startswith("⛔ <b>Blocked</b> · 7 checks\n• Caption length: caption_length finding:")
    assert "• Also blocking: Picture size, Loudness, Sound sync and 3 more" in body
    assert "<b>What you can do</b>" in body and _visible(page) <= ROOM + 40
    pages = [page]
    while "▶" in [b["text"] for row in rows(fake, mid) for b in row]:
        tap(bot, next(b["callback_data"] for row in rows(fake, mid) for b in row if b["text"] == "▶"), mid)
        pages.append(caption(fake, mid))
    rest = "\n".join(pages[1:])
    assert "⛔ <b>Blocking findings, in full</b>" in "\n".join(pages)
    whole = "the recorded value is outside its limit here. " * 5
    assert ("• Caption length: caption_length finding: " + whole).strip() in "\n".join(pages)   # whole, once
    assert ("• Picture size: dimensions finding: " + whole).strip() in rest
