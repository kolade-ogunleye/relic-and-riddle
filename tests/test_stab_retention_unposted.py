"""Stability release, 18 Dec 2026 (production): the clean-up never freed a run that ended without being posted.

Production's log said "Purged 0 intermediate files (0.00 MB) of 0 finished run(s); 33 pending run(s) left
untouched": only published, rejected and archived runs were "finished", so a run sent back to Regenerate, timed out,
failed or cancelled kept its scene clips and QA frames for good (regenerate 1.9 GB, timeout 0.7 GB, failed 0.2 GB),
on a drive with 7 GB free. What making one again reuses is kept while it can still be made again, and a run that can
still be approved or posted (a timed-out review, a Reel a retry can send) keeps the scene clips its AI label traces."""
import json
import os
import time
from datetime import UTC, datetime, timedelta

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


def _ended(db, run_id, days=30):
    """Its status changed `days` ago (the age the clean-up goes by)."""
    with db._conn() as conn:
        conn.execute("UPDATE runs SET updated_at = ? WHERE run_id = ?",
                     ((datetime.now(UTC) - timedelta(days=days)).isoformat(), run_id))


def _make(db, out, run_id, topic, status, master=True, resumable=True):
    run = _folder(out, run_id, resumable)
    db.create_run(run_id, topic)
    db.update_run(run_id, status, master_video_path=str(run / "topic_master.mp4") if master else None)
    _ended(db, run_id)
    return run


def _left(run):
    return sorted(name for name in SCRATCH if (run / name).exists())


# Every status a run can end in, alone on its topic (nothing made since): which intermediates the clean-up keeps.
EXPECTED_KEPT = {
    "published": [],                                            # unchanged: all freed
    "rejected": ["motion"],                                     # Make again carries its paid motion clips over
    "regenerate": ["motion"],                                   # sent back, its new version not made yet: the same
    "timeout": ["motion", "parallax"],                          # Resend can reopen it: its AI label traces these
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
    assert freed["run_timeout"] == ["render.tmp", "qa_frames/", "stage_cache/", "audit/"]
    assert "run_pending_approval" not in freed and result["protected"] == 6


# ------------------------------------------------------------------------------- (a) a rejected run
def test_a_rejected_run_made_again_since_is_freed_like_a_finished_run(db, tmp_path):
    out = tmp_path / "output"
    rejected = _make(db, out, "run_a", "t1", "rejected")
    _make(db, out, "run_b", "t1", "published")                      # its topic was made again and posted
    free_run_intermediates(out, db, 7)
    # Make again on run_a is still allowed and would buy its motion clips again: an accepted cost
    assert _left(rejected) == [] and all((rejected / name).is_file() for name in KEPT)


def test_a_rejected_run_younger_than_the_age_rule_is_left(db, tmp_path):
    out = tmp_path / "output"
    run = _make(db, out, "run_a", "t1", "rejected")
    _ended(db, "run_a", days=2)                                     # its folder is old; it was rejected 2 days ago
    assert free_run_intermediates(out, db, 7)["runs"] == [] and _left(run) == sorted(SCRATCH)


def test_a_regenerated_run_keeps_its_clips_while_its_new_version_is_being_made(db, tmp_path):
    out = tmp_path / "output"
    source = _make(db, out, "run_a", "t1", "regenerate")
    _make(db, out, "run_b", "t1", "producing")                     # the new version, reading run_a's motion clips
    free_run_intermediates(out, db, 7)
    assert _left(source) == ["motion"]
    db.update_run("run_b", "failed")                                # it ended: run_a is not made again any more
    free_run_intermediates(out, db, 7)
    assert _left(source) == []


# ------------------------------------------------------------------------------- (b) a failed run
def test_b_a_failed_run_keeps_what_re_render_reuses_until_it_cannot_be_re_rendered(db, tmp_path):
    out = tmp_path / "output"
    failed = _make(db, out, "run_a", "t1", "failed", master=False)
    free_run_intermediates(out, db, 7)
    assert _left(failed) == ["motion", "parallax", "stage_cache"]
    _make(db, out, "run_b", "t1", "rejected")                       # the topic was made again: resume refuses now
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
    control.queue_manual_run(db, {"content_format": "reel",
                                  "extra": ["--regenerate-from", "run_b", "--topic-id", "t2"]})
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


# ------------------------------------------------------------------------------- B1: the AI label after a clean-up
def _traced_run(db, out, run_id, status):
    """A real-photo run: its master's composition names one parallax clip whose record reaches a photo."""
    run = _make(db, out, run_id, "t1", status)
    photo = out.parent / "photo.png"
    photo.write_bytes(b"png")
    clip = run / "parallax" / "scene_01.mp4"
    (run / "parallax" / "scene_01.mp4.lineage.json").write_text(json.dumps(
        {"operation": "procedural_graphic", "sources": [{"path": str(photo)}]}), encoding="utf-8")
    (run / "topic_master.composition.json").write_text(json.dumps({"scenes": [str(clip)]}), encoding="utf-8")
    return run


@pytest.mark.parametrize("status", ["timeout", "failed"])
def test_b1_a_run_that_can_still_post_keeps_the_clips_its_ai_label_traces(db, tmp_path, status, monkeypatch):
    """Reviewer's probe: after the clean-up a timed-out real-photo run read "scene_01.mp4 is missing", and its Reel
    would have been posted with the AI label on. A failed upload a Retry Reel can still send is the same case."""
    from src import ai_label, posting_view
    out = tmp_path / "output"
    run = _traced_run(db, out, "run_t", status)
    _make(db, out, "run_t2", "t1", "published")                     # made since: nothing kept for a remake
    if status == "failed":
        db.record_publication("t1", "run_t", "instagram", "failed", {"failed": {"instagram": "HTTP 500"}})
        monkeypatch.setattr(posting_view, "reel_targets", lambda: ["instagram"])
    before = ai_label.assess_video(run / "topic_master.mp4", {}, setting=False)
    free_run_intermediates(out, db, 7)
    after = ai_label.assess_video(run / "topic_master.mp4", {}, setting=False)
    assert before["on"] is False and after == before
    assert _left(run) == ["motion", "parallax"]


@pytest.mark.parametrize("short", [None, "failed", "published", "unknown"])
def test_b1_a_published_reel_whose_short_can_still_be_posted_keeps_its_clips(db, tmp_path, monkeypatch, short):
    """Post Short now builds the Short's envelope from the published Reel's master, tracing its scene clips: freed 7
    days after the Reel posted, its Short would go up with the AI label on."""
    from src import ai_label, config
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    out = tmp_path / "output"
    run = _traced_run(db, out, "run_p", "published")
    db.record_approval("run_p", "t1")
    db.update_approval_decision("run_p", "approved", decided_by="card")
    db.record_publication("t1", "run_p", "instagram", "published", {"post_urls": {"instagram": "x"}})
    if short:
        db.record_publication("t1", "run_p", "youtube-shorts", short, {})
    _ended(db, "run_p")
    before = ai_label.assess_video(run / "topic_master.mp4", {}, setting=False)
    free_run_intermediates(out, db, 7)
    can_post = short in (None, "failed")
    assert _left(run) == (["motion", "parallax"] if can_post else [])
    if can_post:
        assert ai_label.assess_video(run / "topic_master.mp4", {}, setting=False) == before and before["on"] is False


def test_b1_with_shorts_off_a_published_reel_is_freed_as_before(db, tmp_path, monkeypatch):
    from src import config
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)
    out = tmp_path / "output"
    run = _traced_run(db, out, "run_p", "published")
    db.record_approval("run_p", "t1")
    db.update_approval_decision("run_p", "approved", decided_by="card")
    _ended(db, "run_p")
    free_run_intermediates(out, db, 7)
    assert _left(run) == []


def test_b1_a_run_that_cannot_post_any_more_is_freed(db, tmp_path):
    out = tmp_path / "output"
    run = _traced_run(db, out, "run_c", "cancelled")
    free_run_intermediates(out, db, 7)
    assert _left(run) == []


def test_a_folder_without_a_run_record_goes_by_its_own_age(db, tmp_path):
    out = tmp_path / "output"
    old, young = _folder(out, "run_old"), _folder(out, "run_young")
    _old(young, days=2)
    free_run_intermediates(out, db, 7)
    assert _left(old) == [] and _left(young) == sorted(SCRATCH)


# ------------------------------------------------------------------------------- S1: links and junctions
def _link(kind, link, target):
    if kind == "junction":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


# Each platform proves its own link kinds: a junction exists only on Windows, where it needs no privilege. The
# windows-latest shards run this file as an account that is no administrator, as production does, so the [symlink]
# case skips there (no Developer Mode: such an account cannot make a symbolic link; the skip is in Windows' baseline);
# the Windows shard 1 runs it again as the runner's administrator, where it must run and pass (r3 review M2).
LINK_KINDS = ["junction", "symlink"] if os.name == "nt" else ["symlink"]


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_s1_a_run_folder_that_is_a_link_is_never_cleaned_through(db, tmp_path, kind):
    out = tmp_path / "output"
    elsewhere = _folder(tmp_path / "elsewhere", "run_x")            # another checkout's run folder
    out.mkdir()
    try:
        _link(kind, out / "run_x", elsewhere)
    except OSError as e:
        pytest.skip(f"cannot create a {kind} here: {e}")
    db.create_run("run_x", "t1")
    db.update_run("run_x", "published")
    _ended(db, "run_x")
    result = free_run_intermediates(out, db, 7)
    assert _left(elsewhere) == sorted(SCRATCH) and result["runs"] == []


def test_s1_an_intermediate_that_is_a_link_is_not_followed(db, tmp_path):
    """A junction on Windows, a symbolic link elsewhere: what it points at is never emptied."""
    out = tmp_path / "output"
    run = _make(db, out, "run_j", "t1", "published")
    target = tmp_path / "shared_cache"
    target.mkdir()
    (target / "keep.mp4").write_bytes(b"x")
    import shutil
    shutil.rmtree(run / "stage_cache")
    _link(LINK_KINDS[0], run / "stage_cache", target)
    free_run_intermediates(out, db, 7)
    assert (target / "keep.mp4").is_file()
