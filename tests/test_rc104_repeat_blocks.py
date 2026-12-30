"""rc104: a video-check finding that a photograph is shown again holds the release whatever the setting for minor
findings says (production, 2026-12-29: "the photo repeats the frame used in beat 1" was rated minor and passed)."""
import json

from src import best_pass, config, release
from src.models import QAIssue, QAReport

# rev/ob4 qa_report.json as production wrote it (2026-12-29): both findings minor, the release report passed.
OB4 = {"issues": [{"beat": 8, "severity": "minor", "issue": "Declared stand-in: a general view of the site."},
                  {"beat": 9, "severity": "minor",
                   "issue": "Duplicate image: the photo repeats the frame used in beat 1."}],
       "summary": "The reel is generally well-assembled with relevant archive imagery and clear graphics; minor issues "
                  "include a repeated photograph from beat 1 on beat 9 and a declared stand-in on beat 8."}
SAN2 = "Beat 6 and Beat 9 reuse the exact same photo and angle of the bronze head."


def _visual(tmp_path, issues):
    master = tmp_path / "master.mp4"
    master.write_bytes(b"video")
    audit = {"master_sha256": release.sha256_file(master), "issues": [], "score": 100, "certified": True}
    run = {"run_id": "run_v", "topic_id": "t", "master_video_path": str(master), "thumbnail_cover_path": "",
           "thumbnail_grid_path": "", "status": "pending_approval",
           "script_payload": {"self_healing": audit, "video_check": {"run": True, "issues": issues}}}
    report = release.write_release_report(run, dry_run=True)
    return next(c for c in report["checks"] if c["name"] == "visual_checks")


def test_the_recorded_repeat_finding_fails_the_release_with_minor_findings_let_through(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", False)
    visual = _visual(tmp_path, json.loads(json.dumps(OB4["issues"])))
    assert visual["status"] == "fail" and [i["beat"] for i in visual["detail"]] == [9]
    assert [i["beat"] for i in visual["notes"]] == [8]                   # the other minor is still only a note
    assert _visual(tmp_path, [{"beat": 6, "severity": "minor", "issue": SAN2}])["status"] == "fail"


def test_other_minor_findings_still_follow_the_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", False)
    for said in ("Declared stand-in: a general view of the site.", "The photo is slightly soft.",
                 "The caption repeats the word 'the'.", "The narration repeats the date."):
        visual = _visual(tmp_path, [{"beat": 3, "severity": "minor", "issue": said}])
        assert visual["status"] == "pass" and visual.get("minor"), said


def test_a_pass_with_a_photograph_shown_again_ranks_as_held(monkeypatch):
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", False)

    def of(issue):
        qa = QAReport(issues=[QAIssue(beat=9, severity="minor", issue=issue)], summary="")
        return best_pass.rank(qa, {"score": 95, "issues": []}, None, 0)
    assert of(OB4["issues"][1]["issue"])[0] == 1 and of("The photo is slightly soft.")[0] == 0
