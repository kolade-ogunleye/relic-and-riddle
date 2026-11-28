"""Freeze c6 capgate (2026-11-28; audit of dev run 1795857682, items 12-14), ruling 4: what the run reports around the
caption gate. (a) A blocked run's console line counted no Story frames although two were on disk; (b) the log's
"Quality audit 100/100" covered only the timeline audit and was printed before the contrast audit failed; (c) a
visual-check finding that contradicts itself ("'DEDICATED' appears as 'DEDICATED'") was carried into the block
reason. Also: the caption gate's fade dips are a note in the release report (ruling 2)."""
import logging

import pytest

from src import config, release, video_qa
from src.credits import sha256_file


def test_the_outputs_line_reports_what_is_on_disk_for_a_blocked_run(tmp_path):
    import main
    (tmp_path / "stories").mkdir()
    for name in ("story_01_hook.jpg", "story_02_reveal.jpg"):
        (tmp_path / "stories" / name).write_bytes(b"jpg")
    (tmp_path / "carousel_plan.json").write_text("{}", encoding="utf-8")
    res = {"status": "blocked", "error": "Release blocked", "master_video": str(tmp_path / "x_master.mp4")}
    line = main.run_outputs_line(res)
    assert "Story frames on disk: 2" in line and "carousel not drawn" in line and "posting slot" in line
    assert "Stories: 0" not in line
    (tmp_path / "carousel").mkdir()
    for k in (1, 2, 3):
        (tmp_path / "carousel" / f"carousel_slide_{k}.jpg").write_bytes(b"jpg")
    assert main.run_outputs_line(res) == "Story frames on disk: 2, carousel slides: 3"


def test_the_timeline_audit_line_is_named_for_what_it_covers(tmp_path, monkeypatch, caplog):
    auditor = video_qa.QualityAuditor()
    monkeypatch.setattr(auditor, "audit_rendered_timeline",
                        lambda *a, **k: {"score": 100, "certified": True, "issues": []})
    monkeypatch.setattr(video_qa, "text_contrast_audit", lambda *a, **k: {
        "issues": [{"type": "text_contrast", "severity": "major", "issue": "captions: 2.00:1"}],
        "captions": None, "score": 90, "certified": False})
    master = tmp_path / "m_master.mp4"
    master.write_bytes(b"video")
    with caplog.at_level(logging.INFO, logger=video_qa.log.name):
        out = auditor.certify(master, [], [], tmp_path)
    assert out["certified"] is False
    lines = [r.getMessage() for r in caplog.records]
    assert not any(m.startswith("Quality audit: score=100") for m in lines)
    assert any(m.startswith("Timeline audit (the master's timeline only") and "score=100/100" in m for m in lines)
    assert any(m.startswith("Quality audit (every surface") and "certified=False" in m for m in lines)


# A pure self-contradiction: the identical pair, and nothing else claimed (the quoted texts all name the same words).
DEDICATED = ("The caption says 'DEDICATED IN AD 128', but the text 'DEDICATED' appears as 'DEDICATED' while the "
             "narration reads 'dedicated in AD 128' (the caption card text has 'DEDICATED' spelled correctly).")
# The real finding of dev run 1795857682 (release_report.json): it ALSO says the transcription is missing words, a
# claim about the narration. Lander ruling (2026-11-28, final): it is KEPT, at its severity (minor).
REAL_DEDICATED = "The caption says 'DEDICATED IN AD 128', but the text 'DEDICATED' appears as 'DEDICATED' while the narration reads 'dedicated in AD 128' (transcription is missing the initial part of sentence 'At the Pantheon in Rome, Italy, dedicated in AD 128', but the caption card text has 'DEDICATED IN AD 128' with 'DEDICATED' spelled correctly; however, the timeline card in beat 8 matches)."


def test_a_finding_the_checker_contradicts_is_dropped_and_counted():
    assert release.checker_false_positive({"severity": "minor", "issue": DEDICATED})
    assert not release.checker_false_positive({"issue": "the text 'DEDICATED' appears as 'DEDICTED' in beat 2"})
    assert not release.checker_false_positive({"issue": "a modern car under 'ancient surveyors'"})
    assert release.checker_false_positive({"issue": "the label ‘ROME’ is shown as ‘ROME’"})


def _run(master, payload):
    return {"run_id": "run_c", "topic_id": "t", "master_video_path": str(master), "script_payload": payload,
            "thumbnail_cover_path": "", "thumbnail_grid_path": "", "status": "pending_approval"}


def test_the_release_report_drops_the_contradicted_finding_and_notes_the_fade_dips(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", True)
    master = tmp_path / "x_master.mp4"
    master.write_bytes(b"video")
    dips = [{"t": 48.2, "contrast": 2.22, "frames": 1, "from": 48.2, "burst": 33, "text": "a timeless / question"}]
    quality = {"master_sha256": sha256_file(master), "issues": [],
               "atomic_breakdown": {"text_contrast": {"captions": {"dips": dips, "allowance_frames": 2, "min": 7.29}}}}
    look = {"run": True, "issues": [{"beat": 2, "severity": "minor", "issue": DEDICATED, "where": "beat 2, 0:04-0:09"}]}
    report = release.write_release_report(_run(master, {"self_healing": quality, "video_check": look}), dry_run=True)
    visual = next(c for c in report["checks"] if c["name"] == "visual_checks")
    assert visual["status"] == "pass"
    assert visual["checker_false_positives"]["count"] == 1
    assert not any("DEDICATED" in p for p in release.release_problems(report, dry_run=True))
    fades = next(c for c in report["checks"] if c["name"] == "caption_fades")
    assert fades["status"] == "pass" and fades["note"] and "2.22:1 at 48.20s" in fades["detail"]


def test_the_test_command_prints_what_a_blocked_run_left_on_disk(tmp_path, monkeypatch, capsys):
    import main
    (tmp_path / "stories").mkdir()
    for name in ("story_01_hook.jpg", "story_02_reveal.jpg"):
        (tmp_path / "stories" / name).write_bytes(b"jpg")
    (tmp_path / "carousel_plan.json").write_text("{}", encoding="utf-8")

    class Blocked:   # run_cycle's result on a gate block: no "stories" or "carousel" keys
        def run_cycle(self, *a, **k):
            return {"run_id": "r", "topic_id": "t", "decision": None, "status": "blocked", "error": "Release blocked",
                    "master_video": str(tmp_path / "x_master.mp4")}
    monkeypatch.setattr(main, "PipelineCoordinator", Blocked)
    assert main.main(["test"]) == 1
    out = capsys.readouterr().out
    assert "Story frames on disk: 2" in out and "carousel not drawn" in out and "Stories: 0" not in out


# ---------------------------------------------------------------- lander ruling 2 (follow-up): fail closed
CAPS = ("[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n\n[Events]\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,CapBox,,0,0,0,,{\\pos(300,1100)\\p1}m 0 0 l 400 0{\\p0}\n"
        "Dialogue: 1,0:00:01.00,0:00:02.00,CapText,,0,0,0,,{\\pos(540,1150)\\q2}STONE\n")


def _captioned(tmp_path, video=True):
    ass = tmp_path / "x_master_captions.ass"
    ass.write_text(CAPS, encoding="utf-8")
    master = tmp_path / "x_master.mp4"
    if video:
        master.write_bytes(b"video")
    return master, ass


def _blocking(audit):
    return [i["issue"] for i in audit["issues"] if i["severity"] == "major"]


def test_a_caption_measure_that_errors_fails_closed(tmp_path, monkeypatch):
    master, ass = _captioned(tmp_path)

    def broken(*a, **k):
        raise RuntimeError("ffmpeg exited 1")
    monkeypatch.setattr(video_qa, "caption_contrast", broken)
    audit = video_qa.text_contrast_audit(tmp_path, master, ass)
    assert audit["certified"] is False
    assert _blocking(audit) == ["caption contrast could not be measured (RuntimeError: ffmpeg exited 1)"]


def test_a_caption_measure_that_returns_nothing_fails_closed(tmp_path, monkeypatch):
    master, ass = _captioned(tmp_path)
    for result, why in (({"samples": [], "min": None, "bursts": 0, "under": [], "dips": []}, "no caption burst"),
                        ({"samples": [{"t": 1.5, "contrast": None}], "min": None, "bursts": 1, "under": [],
                          "dips": []}, "no measurable glyphs"),
                        ({"samples": [], "min": None, "bursts": 1, "under": [], "dips": []}, "no frame on the master")):
        monkeypatch.setattr(video_qa, "caption_contrast", lambda *a, _r=result, **k: _r)
        audit = video_qa.text_contrast_audit(tmp_path, master, ass)
        assert audit["certified"] is False and why in _blocking(audit)[0], (why, audit["issues"])
    master.unlink()   # captions with no master to read them on
    audit = video_qa.text_contrast_audit(tmp_path, master, ass)
    assert audit["certified"] is False and "could not be measured" in _blocking(audit)[0]


def test_a_master_without_captions_is_not_failed(tmp_path):
    master, ass = _captioned(tmp_path)
    ass.write_text("[Events]\n", encoding="utf-8")
    assert video_qa.text_contrast_audit(tmp_path, master, ass)["certified"] is True
    ass.unlink()
    assert video_qa.text_contrast_audit(tmp_path, master, ass)["certified"] is True


def test_a_contrast_audit_that_crashes_fails_the_quality_audit(tmp_path, monkeypatch):
    auditor = video_qa.QualityAuditor()
    monkeypatch.setattr(auditor, "audit_rendered_timeline",
                        lambda *a, **k: {"score": 100, "certified": True, "issues": []})

    def crash(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(video_qa, "text_contrast_audit", crash)
    master = tmp_path / "m_master.mp4"
    master.write_bytes(b"video")
    out = auditor.certify(master, [], [], tmp_path)
    assert out["certified"] is False
    assert [i["severity"] for i in out["issues"]] == ["major"]
    assert out["issues"][0]["issue"] == "caption contrast could not be measured (OSError: disk full)"


def test_the_release_check_fails_when_the_captions_could_not_be_measured(tmp_path, monkeypatch):
    master, ass = _captioned(tmp_path)

    def broken(*a, **k):
        raise RuntimeError("no frames decoded")
    monkeypatch.setattr(video_qa, "caption_contrast", broken)
    audit = video_qa.text_contrast_audit(tmp_path, master, ass)
    quality = {"master_sha256": sha256_file(master), "issues": audit["issues"]}
    report = release.write_release_report(_run(master, {"self_healing": quality, "video_check": {"issues": []}}),
                                          dry_run=True)
    visual = next(c for c in report["checks"] if c["name"] == "visual_checks")
    assert visual["status"] == "fail"
    assert any("caption contrast could not be measured (RuntimeError: no frames decoded)" in p
               for p in release.release_problems(report, dry_run=True))


# ---------------------------------------------------------------- review round, ruling B2: drop only a finding with no other claim
@pytest.mark.parametrize("text, dropped", [
    (DEDICATED, True),
    (REAL_DEDICATED, False),
    ("The text 'ROME' appears as 'ROME'.", True),
    # the reviewer's six: each reports a real caption-versus-narration problem, so each is KEPT (ruling, final)
    ("The text 'ROME' appears as 'ROME'; the caption is out of sync with the narration by two seconds", False),
    ("The text 'ROME' appears as 'ROME', but the caption is missing the narrator's last word", False),
    ("The text 'ROME' appears as 'ROME'; it shows up late against the voiceover", False),
    ("The text 'ROME' appears as 'ROME' but the caption is cut off before the spoken line ends", False),
    ("The text 'ROME' appears as 'ROME' although the narration says Athens, so the caption is wrong for the audio",
     False),
    ("The text 'AD 128' appears as 'AD 128' while the narrator says one hundred twenty six; the date on screen does "
     "not match what is spoken", False),
    ("'ROME' appears as 'ROME', but the caption misspells 'PANTHEON' as 'PANTHOEN'", False),
    ("The text 'DEDICATED' appears as 'DEDICATED' but the caption is cut off at the right edge of the frame", False),
    ("the text 'ROME' appears as 'ROME' and the text 'PANTHEON' appears as 'PANTHOEN'", False),
    ("The text 'ROME' appears as 'ROME' (the caption is cropped by the plate)", False),
    ("The text 'ROME' appears as 'ROME' while the photo shows 'PARIS'", False),
], ids=["pure_self_contradiction", "real_dedicated_kept", "bare_pair", "out_of_sync", "missing_last_word",
        "late_against_voiceover", "cut_off_before_spoken_end", "wrong_for_audio", "date_not_spoken",
        "other_pair_misspelt", "cut_off", "two_pairs_one_differs", "parenthetical_crop", "other_quoted_text"])
def test_a_finding_is_dropped_only_when_it_claims_nothing_else(text, dropped):
    assert release.checker_false_positive({"severity": "major", "issue": text}) is dropped


def test_a_finding_with_another_claim_keeps_its_severity_and_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", False)
    master = tmp_path / "x_master.mp4"
    master.write_bytes(b"video")
    quality = {"master_sha256": sha256_file(master), "issues": []}
    cut = "The text 'DEDICATED' appears as 'DEDICATED' but the caption is cut off at the right edge of the frame"
    look = {"run": True, "issues": [{"beat": 2, "severity": "major", "issue": cut}]}
    report = release.write_release_report(_run(master, {"self_healing": quality, "video_check": look}), dry_run=True)
    visual = next(c for c in report["checks"] if c["name"] == "visual_checks")
    assert visual["status"] == "fail" and "checker_false_positives" not in visual
    assert any("cut off" in p for p in release.release_problems(report, dry_run=True))


def test_the_fade_note_lists_fade_frames_with_no_reading(tmp_path):
    master = tmp_path / "x_master.mp4"
    master.write_bytes(b"video")
    unread = [{"t": 12.3, "frames": 1, "from": 12.3, "burst": 4, "text": "x", "contrast": None,
               "why": "only 40 px of glyph ink"}]
    quality = {"master_sha256": sha256_file(master), "issues": [], "atomic_breakdown": {"text_contrast": {
        "captions": {"dips": [], "unread": unread, "allowance_frames": 2, "min": 8.0}}}}
    report = release.write_release_report(_run(master, {"self_healing": quality, "video_check": {"issues": []}}),
                                          dry_run=True)
    fades = next(c for c in report["checks"] if c["name"] == "caption_fades")
    assert fades["status"] == "pass" and "12.30s" in fades["detail"] and "only 40 px of glyph ink" in fades["detail"]


def test_the_real_dedicated_finding_is_kept_as_a_minor_note(tmp_path, monkeypatch):
    """Lander ruling (2026-11-28, final): the real DEDICATED finding also talks about the transcription, so it is kept
    at its severity: minor, a note beside a pass when minor findings do not block, never dropped."""
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", False)
    master = tmp_path / "x_master.mp4"
    master.write_bytes(b"video")
    quality = {"master_sha256": sha256_file(master), "issues": []}
    look = {"run": True, "issues": [{"beat": 2, "severity": "minor", "issue": REAL_DEDICATED, "where": "beat 2"}]}
    report = release.write_release_report(_run(master, {"self_healing": quality, "video_check": look}), dry_run=True)
    visual = next(c for c in report["checks"] if c["name"] == "visual_checks")
    assert visual["status"] == "pass" and "checker_false_positives" not in visual
    assert any("transcription is missing" in str(d.get("issue")) for d in visual["detail"])


def test_the_fade_note_is_a_summary_not_the_list(tmp_path):
    """Lander ruling (final): the caption_fades note gives the count, the lowest value with its time and the longest
    dip in frames; the full list stays in the per-frame record, not in the release report."""
    master = tmp_path / "x_master.mp4"
    master.write_bytes(b"video")
    dips = [{"t": round(1.0 + k, 3), "contrast": 4.0 - k * 0.01, "frames": 1 + (k == 7), "from": 1.0 + k, "burst": k,
             "text": f"burst {k}"} for k in range(65)]
    quality = {"master_sha256": sha256_file(master), "issues": [], "atomic_breakdown": {"text_contrast": {
        "captions": {"dips": dips, "unread": [], "allowance_frames": 2, "min": 7.29}}}}
    report = release.write_release_report(_run(master, {"self_healing": quality, "video_check": {"issues": []}}),
                                          dry_run=True)
    fades = next(c for c in report["checks"] if c["name"] == "caption_fades")
    assert fades["summary"]["dips"] == {"count": 65, "lowest": 3.36, "lowest_at": 65.0, "longest_frames": 2}
    assert "65 caption moment(s)" in fades["detail"] and "3.36:1 at 65.00s" in fades["detail"]
    assert "the longest 2 frames" in fades["detail"] and "caption_frames.json" in fades["detail"]
    assert "dips" not in fades and "burst 3" not in fades["detail"]

