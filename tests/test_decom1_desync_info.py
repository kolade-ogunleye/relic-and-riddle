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


def _frames(video, times, out_dir):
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


def test_the_card_shows_them_as_notes_in_plain_words(tmp_path, monkeypatch):
    payload = {"title": "T", "narration_script": "word " * 20, "self_healing": _audit(tmp_path, monkeypatch)}
    card = TelegramApprovalBot.format_card_text(payload, "run_x")
    assert "2 note(s)" in card
    assert "Beat 2: the scale graphic appears without the words it shows nearby" in card
    assert "missing narration keywords" not in card
    assert "Beat 4: the graphic graphic_numbers.mp4 is on screen" in card
