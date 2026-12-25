"""Decommission 2026-12-08 (row 2): the graphic keyword-sync audit (semantic_desync, temporal_desync) had 0 true
positives in 74 runs, 2 false blocks and 3 re-renders. Both are info: a note on the review card, never a block, a
lower score or a re-render; the placement repair that only they fed is gone."""
from PIL import Image

from src import config, scene_planner, video_qa
from src.credits import sha256_file
from src.lineage import record_graphic
from src.release import write_release_report
from src.telegram_bot import TelegramApprovalBot
from src.video_qa import QualityAuditor, audit_scene_feedback


def _graphic(tmp_path, name, inputs):
    code = tmp_path / "draw.py"
    code.write_bytes(b"drawing code")
    graphic = tmp_path / name
    graphic.write_bytes(b"graphic")
    record_graphic(graphic, code, inputs)
    return graphic


def _frames(video, times, out_dir, width=540):
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, _ in enumerate(times, 1):
        im = Image.new("L", (54, 96))
        im.putdata([40 + (x * 7 + y * 3) % 30 for y in range(96) for x in range(54)])
        paths.append(out_dir / f"qa_{i:02d}.jpg")
        im.convert("RGB").save(paths[-1])
    return paths


def _audit(tmp_path, monkeypatch):
    """One graphic its words never name (semantic) and one shown well after them (temporal), in a master that
    passes every other check."""
    clean = {"integrated_lufs": config.TARGET_LUFS, "true_peak_dbtp": config.TARGET_TRUE_PEAK - 1}
    monkeypatch.setattr(video_qa, "measure_program_loudness", lambda path: clean)
    monkeypatch.setattr(video_qa, "extract_frames", _frames)
    master = tmp_path / "master.mp4"
    master.write_bytes(b"master")
    captions = tmp_path / "master_captions.ass"
    captions.write_text("[Events]\n", encoding="utf-8")
    scale = _graphic(tmp_path, "graphic_scale.mp4", {"payload": {"scale_fact": {
        "value": 280, "unit": "ft", "subject": "Underground city", "dimension": "depth"}}})
    numbers = _graphic(tmp_path, "graphic_numbers.mp4", {"payload": {"stat_cards": [{"value": "estimated 107 ft",
                                                                                      "label": "Height"}]}})
    timeline = [{"asset": str(tmp_path / "hook.jpg"), "start": 0.0, "end": 4.0, "text": "A quiet village"},
                {"asset": str(scale), "start": 4.0, "end": 9.0, "text": "a wall gave way"},
                {"asset": str(tmp_path / "photo.jpg"), "start": 9.0, "end": 14.0, "text": "It rises 107 feet"},
                {"asset": str(numbers), "start": 14.0, "end": 19.0, "text": "above the courtyard, 107 feet"}]
    words = [{"word": "107", "start": 11.5, "dur": 0.3}, {"word": "courtyard", "start": 15.0, "dur": 0.3}]
    return QualityAuditor().audit_rendered_timeline(master, timeline, words, out_dir=tmp_path / "audit",
                                                    caption_path=captions)


def test_both_findings_are_info_and_cost_no_score(tmp_path, monkeypatch):
    audit = _audit(tmp_path, monkeypatch)
    found = {i["type"]: i["severity"] for i in audit["issues"]}
    assert found == {"semantic_desync": "info", "temporal_desync": "info"}
    assert audit["score"] == 100 and audit["certified"] is True


def test_neither_finding_triggers_a_re_render(tmp_path, monkeypatch):
    assert audit_scene_feedback(_audit(tmp_path, monkeypatch)) == ""
    assert not hasattr(scene_planner, "repair_placement") and not hasattr(scene_planner, "placement_only")


def test_they_never_block_the_release_even_when_minor_findings_do(tmp_path, monkeypatch):
    audit = _audit(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", True)
    master = tmp_path / "master.mp4"
    run = {"master_video_path": str(master), "script_payload": {
        "self_healing": dict(audit, master_sha256=sha256_file(master)), "video_check": {"run": True, "issues": []}}}
    visual = next(c for c in write_release_report(run, dry_run=True)["checks"] if c["name"] == "visual_checks")
    assert visual["status"] == "pass"


def test_the_card_shows_them_as_reel_graphic_notes_in_plain_words(tmp_path, monkeypatch):
    """Review of rc-decom1 (F1): the notes were listed under "Look at the stills and cover" as "semantic_desync: ..."
    and "temporal_desync: ... graphic_numbers.mp4 ...". They are the Reel's graphics, named as the operator sees
    them."""
    payload = {"title": "T", "narration_script": "word " * 20, "self_healing": _audit(tmp_path, monkeypatch)}
    card = TelegramApprovalBot.format_card_text(payload, "run_x")
    assert "Reel graphics: 2 note(s)" in card
    assert "Beat 2: the scale comparison appears without the words it shows nearby" in card
    assert "Beat 4: the number card is on screen 2.5 s after the narration names it" in card
    assert "_desync" not in card and ".mp4" not in card and "missing narration keywords" not in card
    assert "Look at the stills and cover" not in card                     # nothing about the stills was found


def test_a_still_note_keeps_its_own_heading_beside_them(tmp_path, monkeypatch):
    audit = _audit(tmp_path, monkeypatch)
    audit["issues"].append({"type": "carousel_slide_look", "card": "carousel_slide_02.jpg", "severity": "info",
                            "issue": "The title crosses the blade it names."})
    card = TelegramApprovalBot.format_card_text({"title": "T", "narration_script": "word " * 20,
                                                 "self_healing": audit}, "run_x")
    stills = card.index("Look at the stills and cover: 1 note(s)")
    assert "crosses the blade" in card[stills:] and "number card" not in card[stills:]
    assert card.index("Reel graphics: 2 note(s)") < stills


def test_an_info_note_does_not_keep_a_repaired_beat_live_in_the_ledger(db, tmp_path):
    """Review of rc-decom1 (F2): a re-render repaired beat 2's picture, but the keyword note left on beat 2 kept the
    repair line counted as a recurring video finding."""
    import json

    from src import improve
    db.create_run("run_n", "01_topic")
    (tmp_path / "qa_report.json").write_text(json.dumps({"issues": []}))
    payload = {"self_healing_actions": [{"attempt": 1, "fixing": [
        "Beat 2: The background image is a museum wall placard rather than the clock the narration names."]}],
        "self_healing": {"issues": [{"type": "semantic_desync", "severity": "info", "scene_index": 1,
                                     "card": video_qa.REEL_GRAPHIC, "issue": "Beat 2: the map appears without ..."}]}}
    improve.collect_run(db, "run_n", tmp_path, payload)
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM findings WHERE source = 'self_healing'").fetchone()[0] == 0
    # a finding that reports a defect on the beat still keeps it (as before)
    payload["self_healing"]["issues"][0]["severity"] = "minor"
    improve.collect_run(db, "run_n", tmp_path, payload)
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM findings WHERE source = 'self_healing'").fetchone()[0] == 1
