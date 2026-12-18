"""Stability release, 18 Dec 2026 (production): the clean-up never freed a run that ended without being posted.

Production's log said "Purged 0 intermediate files (0.00 MB) of 0 finished run(s); 33 pending run(s) left
untouched": only published, rejected and archived runs were "finished", so a run sent back to Regenerate, timed out,
failed or cancelled kept its scene clips and QA frames for good (regenerate 1.9 GB, timeout 0.7 GB, failed 0.2 GB),
on a drive with 7 GB free. Those runs are never posted any more; what making one again reuses is kept while it can
still be made again."""
import json
import os
import time

import pytest

from src.db import PipelineDatabase
from src.retention import SCRATCH_DIRS, free_run_intermediates

SCRATCH = sorted(SCRATCH_DIRS) + ["render.tmp"]
KEPT = ["topic_master.mp4", "voiceover.wav", "checkpoints.json", "verified_script.json", "provenance.json"]


@pytest.fixture
def db(tmp_path):
    """A database whose topic bank has the topics these runs are of (t1, t2, and one per status)."""
    ids = ["t1", "t2"] + [f"t_{status}" for status in EXPECTED_KEPT]
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [{"id": i, "title": i, "hook": "h", "location": {"name": "X", "country": "Y"}}
                                           for i in ids]}), encoding="utf-8")
    return PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)


def _old(path, days=30):
    then = time.time() - days * 86400
    os.utime(path, (then, then))


def _folder(out, run_id, resumable=True):
    run = out / run_id
    for name in SCRATCH_DIRS:
        (run / name).mkdir(parents=True)
        (run / name / "scene_01.mp4").write_bytes(b"clip")
    for name in KEPT + ["render.tmp"]:
        (run / name).write_bytes(b"x")
    (run / "checkpoints.json").write_text(json.dumps({"script": {}} if resumable else {}), encoding="utf-8")
    _old(run)
    return run


def _make(db, out, run_id, topic, status, master=True, resumable=True):
    run = _folder(out, run_id, resumable)
    db.create_run(run_id, topic)
    db.update_run(run_id, status, master_video_path=str(run / "topic_master.mp4") if master else None)
    return run


def _left(run):
    return sorted(name for name in SCRATCH if (run / name).exists())


# Every status a run can end in, alone on its topic (nothing made since): which intermediates the clean-up keeps.
EXPECTED_KEPT = {
    "published": [],                                            # unchanged: all freed
    "rejected": ["motion"],                                     # Make again carries its paid motion clips over
    "regenerate": ["motion"],                                   # sent back, its new version not made yet: the same
    "timeout": [],                                              # never made again; a Resend needs only kept files
    "cancelled": [],
    "failed": ["motion", "parallax", "stage_cache"],            # Re-render resumes from its checkpoints and clips
    "timed_out": ["motion", "parallax", "stage_cache"],
    "pending_approval": SCRATCH,                                # never touched
    "scheduled": SCRATCH,
    "producing": SCRATCH,
    "simulated": SCRATCH,                                       # a dry run can still be posted for real
    "approved": SCRATCH,
    "publish_unknown": SCRATCH,
}


def test_which_files_each_status_keeps(db, tmp_path):
    out = tmp_path / "output"
    runs = {status: _make(db, out, f"run_{status}", f"t_{status}", status) for status in EXPECTED_KEPT}
    result = free_run_intermediates(out, db, 7)
    for status, run in runs.items():
        assert _left(run) == sorted(EXPECTED_KEPT[status]), status
        assert all((run / name).is_file() for name in KEPT), status   # masters, narration, records: always kept
    freed = {r["run"]: r["removed"] for r in result["runs"]}
    assert freed["run_failed"] == ["render.tmp", "qa_frames/", "audit/"]
    assert "run_pending_approval" not in freed and result["protected"] == 6


# ------------------------------------------------------------------------------- (a) a rejected run
def test_a_rejected_run_made_again_since_is_freed_like_a_finished_run(db, tmp_path):
    out = tmp_path / "output"
    rejected = _make(db, out, "run_a", "t1", "rejected")
    _make(db, out, "run_b", "t1", "published")                      # its topic was made again and posted
    free_run_intermediates(out, db, 7)
    assert _left(rejected) == [] and all((rejected / name).is_file() for name in KEPT)


def test_a_rejected_run_younger_than_the_age_rule_is_left(db, tmp_path):
    out = tmp_path / "output"
    run = _make(db, out, "run_a", "t1", "rejected")
    _old(run, days=2)
    assert free_run_intermediates(out, db, 7)["runs"] == [] and _left(run) == sorted(SCRATCH)


def test_a_regenerated_run_keeps_its_clips_while_its_new_version_is_being_made(db, tmp_path):
    out = tmp_path / "output"
    source = _make(db, out, "run_a", "t1", "regenerate")
    _make(db, out, "run_b", "t1", "producing")                     # the new version, reading run_a's motion clips
    free_run_intermediates(out, db, 7)
    assert _left(source) == ["motion"]
    db.update_run("run_b", "failed")                                # it ended: run_a is not made again any more
    _old(source)                                                    # (the first clean-up touched its folder)
    free_run_intermediates(out, db, 7)
    assert _left(source) == []


# ------------------------------------------------------------------------------- (b) a failed run
def test_b_a_failed_run_keeps_what_re_render_reuses_until_it_cannot_be_re_rendered(db, tmp_path):
    out = tmp_path / "output"
    failed = _make(db, out, "run_a", "t1", "failed", master=False)
    free_run_intermediates(out, db, 7)
    assert _left(failed) == ["motion", "parallax", "stage_cache"]
    _make(db, out, "run_b", "t1", "rejected")                       # the topic was made again: resume refuses now
    _old(failed)
    free_run_intermediates(out, db, 7)
    assert _left(failed) == []


def test_b_a_failed_run_before_its_fact_checked_script_reuses_nothing(db, tmp_path):
    out = tmp_path / "output"
    failed = _make(db, out, "run_a", "t1", "failed", master=False, resumable=False)
    free_run_intermediates(out, db, 7)
    assert _left(failed) == []


def test_b_a_run_whose_re_render_or_new_version_is_queued_is_untouched(db, tmp_path):
    from src import control
    out = tmp_path / "output"
    failed = _make(db, out, "run_a", "t1", "failed")
    rejected = _make(db, out, "run_b", "t2", "rejected")
    for run_id in ("run_a", "run_b"):
        _make(db, out, run_id + "2", "t1" if run_id == "run_a" else "t2", "published")   # made since
    control.queue_manual_run(db, {"content_format": "reel", "resume": "run_a"})
    control.queue_manual_run(db, {"content_format": "reel", "extra": ["--regenerate-from", "run_b", "--topic-id", "t2"]})
    free_run_intermediates(out, db, 7)
    assert _left(failed) == sorted(SCRATCH) and _left(rejected) == sorted(SCRATCH)


# ------------------------------------------------------------------------------- (c) live runs
@pytest.mark.parametrize("status", ["pending_approval", "scheduled", "producing"])
def test_c_a_live_run_is_untouched_even_with_a_newer_run(db, tmp_path, status):
    out = tmp_path / "output"
    run = _make(db, out, "run_a", "t1", status)
    _make(db, out, "run_b", "t1", "published")
    free_run_intermediates(out, db, 7)
    assert _left(run) == sorted(SCRATCH)


def test_c_an_ended_run_with_a_live_booking_or_an_open_review_is_untouched(db, tmp_path):
    out = tmp_path / "output"
    booked = _make(db, out, "run_a", "t1", "failed")
    reviewed = _make(db, out, "run_b", "t2", "timeout")
    for run_id, topic in (("run_a2", "t1"), ("run_b2", "t2")):
        _make(db, out, run_id, topic, "published")
    db.add_scheduled_post("run_a", "carousel", None, [], status="waiting")
    db.record_approval("run_b", "t2", 5)                            # a Resend reopened its review
    free_run_intermediates(out, db, 7)
    assert _left(booked) == sorted(SCRATCH) and _left(reviewed) == sorted(SCRATCH)
