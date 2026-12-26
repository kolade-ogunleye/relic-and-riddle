"""rc97 (operator's goal, 2026-12-26): the best pass goes on, whole (src/best_pass.py).

Of 36 repaired runs 2 ended worse than a pass before it, since the last pass always went on. These drive the real render
stage offline (tests/test_d16_graphic_repair._setup) with a renderer that writes a master and its records for each
pass."""
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from src import best_pass, config
from src.models import QAIssue, QAReport
from src.operator_jobs import JobCancelled
from tests.test_d16_graphic_repair import _photos, _setup

WRONG = "The picture shows a modern road, which contradicts the narration."
STEM = "01_topic_master"


def _report(*rows):
    return QAReport(summary="", issues=[QAIssue(beat=b, severity=s, issue=WRONG) for b, s in rows])


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture
def stage(db, monkeypatch, tmp_path, curated_payload):
    """`stage(reports, ...)` runs the render stage; .run is its folder, .payload what it recorded, .passes the masters
    rendered. Every pass changes the plan (a flagged photo moves), so no repair stops as unchanged."""
    import main
    photos = _photos(tmp_path)

    class Stage:
        run, payload, passes, scores, sent = tmp_path / "run", None, [], {}, []
        on_compose = on_plan = None

        def __call__(self, reports, again=False):
            coord, _renders, start = _setup(db, monkeypatch, tmp_path, photos, self.plan, reports, drawn=())
            self.coord, self.plans = coord, 0
            monkeypatch.setattr(coord.video_composer, "compose_video", self.compose)
            monkeypatch.setattr(main, "render_parallax", self.parallax)
            monkeypatch.setattr(main.QualityAuditor, "certify", self.audit)
            monkeypatch.setattr(coord, "_auto_approve_allowed", lambda *a, **k: False)
            monkeypatch.setattr(coord, "_decide_review", lambda *a, **k: (None, None))   # the review waits
            monkeypatch.setattr(coord.video_composer, "make_review_proxy", lambda m, o: Path(shutil.copy2(m, o)))
            monkeypatch.setattr(coord.telegram_bot, "send_approval_request", lambda *a: self.sent.append(a))
            self.run.mkdir(exist_ok=True)
            covers = [Path(shutil.copy2(photos[0], self.run / n)) for n in ("thumbnail_cover.jpg", "grid.jpg")]
            monkeypatch.setattr(coord.visual_engine, "generate_thumbnails", lambda *a, **k: covers)
            for name in ("v.mp3", "bed.wav"):
                (tmp_path / name).write_bytes(b"sound")
            if not again:
                db.create_run("r_best", "01_topic")
            self.payload = dict(curated_payload, caption="Story.")
            return start(self.payload, self.run, "r_best")

        def plan(self, media, feedback):
            self.plans += 1
            if self.on_plan:
                self.on_plan(self.plans)
            k = self.plans % len(photos)
            return photos[k:] + photos[:k]

        def parallax(self, scenes, durations, folder, *a, **k):
            """A clip per scene, at its place in the video, a new file each (parallax.render_scenes)."""
            folder.mkdir(parents=True, exist_ok=True)
            clips = [folder / f"scene_{i:02d}.mp4" for i in range(1, len(scenes) + 1)]
            for clip, scene in zip(clips, scenes, strict=True):
                clip.unlink(missing_ok=True)
                clip.write_text(Path(scene).name)
            return clips

        def compose(self, scenes, voice, bed, words, total, out, **k):
            self.passes.append([Path(s).read_text() for s in scenes])
            n = len(self.passes)
            out.write_bytes(f"master of pass {n}".encode())
            if self.on_compose:
                self.on_compose(n)
            out.with_name(out.stem + "_captions.ass").write_text(f"captions {n}")
            out.with_suffix(".composition.json").write_text(json.dumps(
                {"pass": n, "scenes": {str(p): _sha(p) for p in scenes}}))
            (self.run / "graphics").mkdir(exist_ok=True)
            (self.run / "graphics" / f"only_pass_{n}.jpg").write_bytes(b"x")

        def audit(self, *a, video_path, **k):
            n = len(self.passes)
            return {"score": self.scores.get(n, 100), "issues": [], "master_sha256": _sha(video_path), "pass": n}

        def stands(self, n):
            """Every file and record of the run belongs to pass `n`."""
            run, master = self.run, self.run / f"{STEM}.mp4"
            assert master.read_bytes() == f"master of pass {n}".encode()
            assert (run / f"{STEM}_captions.ass").read_text() == f"captions {n}"
            assert json.loads(master.with_suffix(".composition.json").read_text())["pass"] == n
            coverage = json.loads((run / "beat_coverage.json").read_text(encoding="utf-8"))
            assert [b["picture"] for b in coverage["beats"]] == self.passes[n - 1]
            assert self.payload["self_healing"]["master_sha256"] == _sha(master)
            ledger = json.loads((run / "provenance.json").read_text(encoding="utf-8"))
            assert [Path(a["path"]).read_text() for a in ledger["assets"]] == self.passes[n - 1]
            assert all(a["sha256"] == _sha(a["path"]) for a in ledger["assets"])
            from src.telegram_state import review_fingerprint
            signed: dict[str, str] = {}
            review_fingerprint(db, "r_best", assets=signed)                # what the review shows and Approve signs
            assert _sha(master) in str(signed) and _sha(run / "review_proxy.mp4") == _sha(master)
            assert not (run / best_pass.FOLDER).exists()
            return True
    return Stage()


def _said(stage, key):
    return [a[key] for a in stage.payload.get("self_healing_actions") or [] if key in a]


def test_a_repair_that_made_it_worse_never_goes_on(stage):
    stage([_report((2, "major")), _report((2, "major"), (3, "major")), _report((4, "critical"))])
    assert len(stage.passes) == 3 and stage.stands(1)
    assert [i["beat"] for i in stage.payload["video_check"]["issues"]] == [2]
    assert _said(stage, "kept_pass") == [1] and _said(stage, "fixing")
    assert sorted(p.name for p in (stage.run / "graphics").glob("only_*")) == ["only_pass_1.jpg"]


def test_a_repair_that_moved_the_fault_may_still_end_clean(stage):
    """Four of the 36 runs: the flagged beat was mended, another was flagged, and the next pass had none."""
    stage([_report((2, "major")), _report((3, "major"), (4, "major")), _report()])
    assert len(stage.passes) == 3 and stage.stands(3) and not _said(stage, "kept_pass")


def test_a_repair_that_leaves_every_finding_where_it_was_is_the_last(stage):
    stage([_report((2, "major"), (3, "major")), _report((2, "major"), (3, "major")), _report()])
    assert len(stage.passes) == 2 and stage.stands(1)


def test_a_repair_that_helped_goes_on_and_earns_the_next(stage):
    stage([_report((2, "major"), (3, "major")), _report((2, "major")), _report()])
    assert len(stage.passes) == 3 and stage.stands(3)
    assert stage.payload["video_check"]["issues"] == [] and not _said(stage, "kept_pass")


def test_the_middle_pass_can_be_the_best(stage):
    stage([_report((2, "major"), (3, "major")), _report((2, "minor")), _report((2, "critical"))])
    assert len(stage.passes) == 3 and stage.stands(2)
    assert [i["severity"] for i in stage.payload["video_check"]["issues"]] == ["minor"]


def test_a_tie_keeps_the_earlier_pass(stage):
    stage([_report((2, "minor")), _report((4, "minor")), _report((3, "minor"))])
    assert len(stage.passes) == 3, stage.payload["self_healing_actions"]
    assert stage.stands(1)


def test_the_audits_score_decides_between_equal_findings(stage):
    stage.scores = {1: 90, 2: 95, 3: 95}
    stage([_report((2, "minor")), _report((2, "minor")), _report((2, "minor"))])
    assert len(stage.passes) == 3 and stage.stands(2)


def test_the_order_of_passes(monkeypatch):
    monkeypatch.setattr(config, "MINOR_FINDINGS_BLOCK_RELEASE", False)

    def of(*rows, score=100, pictures=0, seen=True, audit=True):
        return best_pass.rank(_report(*rows) if seen else None, {"score": score, "issues": []} if audit else None,
                              None, pictures)
    order = [of(), of(pictures=1), of((1, "minor"), score=95, pictures=1), of((1, "major"), score=100),
             of((1, "major"), score=80), of((1, "critical")), of((1, "major"), (2, "major"))]
    assert order == sorted(order) and len(set(order)) == len(order)
    assert of(seen=False) > of((1, "minor")) and of(audit=False) > of((1, "minor"))      # never better for being unseen


@pytest.mark.parametrize("full", ["before", "during"])
def test_a_full_disk_starts_no_repair_and_loses_nothing(stage, monkeypatch, full):
    if full == "before":
        monkeypatch.setattr(best_pass.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100, 99, 1))
    else:
        real = shutil.copy2

        def copy2(src, dst):
            if best_pass.FOLDER in str(dst) and str(dst).endswith("composition.json"):
                raise OSError(28, "No space left on device")
            return real(src, dst)
        monkeypatch.setattr(best_pass.shutil, "copy2", copy2)
    stage([_report((2, "major")), _report()])
    assert len(stage.passes) == 1 and stage.stands(1)
    assert _said(stage, "not_repaired") and "_" not in _said(stage, "why")[0][:4]


def test_a_disk_that_fills_in_the_repairs_render_leaves_the_pass_before_it(stage):
    def full(n):
        if n == 2:
            raise OSError(28, "No space left on device")
    stage.on_compose = full
    stage([_report((2, "major")), _report()])
    assert len(stage.passes) == 2 and stage.stands(1)
    assert "No space left" in _said(stage, "why")[-1]


def test_an_error_in_the_first_pass_still_fails_the_run(stage):
    def broken(n):
        raise OSError(28, "No space left on device")
    stage.on_compose = broken
    with pytest.raises(OSError):
        stage([_report()])


def test_a_cancel_in_a_repair_stops_the_run_and_a_resume_finds_the_best_pass(stage, db):
    def cancel(n):
        if n == 2:
            raise JobCancelled("Cancelled by operator")     # its master is half written
    stage.on_compose = cancel
    with pytest.raises(JobCancelled):
        stage([_report((2, "major")), _report()])
    assert (stage.run / f"{STEM}.mp4").read_bytes() == b"master of pass 2"
    masters = [p for p in stage.run.rglob("*.mp4") if p.name == f"{STEM}.mp4"]
    assert len(masters) == 2                                # never more than two
    stage.on_compose = None
    stage([_report()], again=True)
    assert len(stage.passes) == 2 and stage.stands(1)       # pass 1 stands again and is not rendered a second time


def test_a_stop_while_putting_back_is_finished_by_the_next_making(tmp_path, monkeypatch):
    run = tmp_path / "run"
    (run / "parallax").mkdir(parents=True)
    files = {f"{STEM}.mp4": b"one", f"{STEM}.srt": b"s1", "parallax/scene_01.mp4": b"c1", "beat_coverage.json": b"{}"}
    for name, data in files.items():
        (run / name).write_bytes(data)
    keeper = best_pass.Keeper(run, STEM)
    assert keeper.offer(1, (0,)) and keeper.save({}) == ""
    assert not (run / f"{STEM}.mp4").exists()               # moved, not copied
    (run / f"{STEM}.mp4").write_bytes(b"two")
    (run / f"{STEM}.srt").write_bytes(b"s2")
    (run / "parallax" / "scene_09.mp4").write_bytes(b"only in pass 2")
    real, moved = best_pass.os.replace, []

    def stops(a, b):
        if len(moved) == 2:
            raise KeyboardInterrupt
        moved.append(b)
        return real(a, b)
    monkeypatch.setattr(best_pass.os, "replace", stops)
    with pytest.raises(KeyboardInterrupt):
        best_pass.put_back(run)
    monkeypatch.setattr(best_pass.os, "replace", real)
    best_pass.resume(run)
    assert {p.relative_to(run).as_posix(): p.read_bytes() for p in run.rglob("*") if p.is_file()} == files


def test_a_kept_pass_that_was_changed_is_never_mixed_with_another(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / f"{STEM}.mp4").write_bytes(b"one")
    keeper = best_pass.Keeper(run, STEM)
    assert keeper.offer(1, (0,)) and keeper.save({}) == ""
    (run / best_pass.FOLDER / f"{STEM}.mp4").write_bytes(b"0ne")
    (run / f"{STEM}.mp4").write_bytes(b"two")
    with pytest.raises(best_pass.PassLost):
        keeper.restore({})
    assert (run / f"{STEM}.mp4").read_bytes() == b"two"
    best_pass.resume(run)
    assert not (run / best_pass.FOLDER).exists() and (run / f"{STEM}.mp4").read_bytes() == b"two"


def test_the_notes_of_the_pass_that_goes_on_stand_again():
    from src import improve
    before = improve.run_notes()
    improve.note("video.picture_relevance", "beat 3 of pass 1", source="crop_choice")
    kept = improve.run_notes()
    improve.supersede("crop_choice", "rendered again")
    improve.note("video.picture_relevance", "beat 5 of pass 2", source="crop_choice")
    improve.stand_on_notes(kept, "pass 1 goes on instead")
    try:
        assert improve.run_notes() == kept
        assert "beat 5 of pass 2" in [n["detail"] for n in improve._superseded]
        assert "beat 3 of pass 1" not in [n["detail"] for n in improve._superseded]
    finally:
        improve.stand_on_notes(before, "test over")
        improve._superseded.clear()


def test_a_small_finding_on_our_own_drawing_starts_no_repair(db, monkeypatch, tmp_path, curated_payload):
    """The narration keeps the drawing on its beat and only a major finding withdraws it: no plan, no search."""
    import main
    from tests.test_d16_graphic_repair import _locked
    photos, plans = _photos(tmp_path), []

    def plan(media, feedback):
        plans.append(feedback)
        return _locked(photos)(media, feedback)
    text = "The map graphic shows its scale bar while the narration names no distance."
    _coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan,
                                    [QAReport(summary="", issues=[QAIssue(beat=2, severity="minor", issue=text)])])
    searched = []
    monkeypatch.setattr(main.beat_images, "source_gaps", lambda *a, **k: searched.append(a) or ([], []))
    db.create_run("r_small", "01_topic")
    payload = dict(curated_payload, caption="Story.")
    start(payload, tmp_path / "run", "r_small")
    assert len(renders) == len(plans) == 1 and not searched
    assert "Repair stopped: beat 2 (graphic_map.mp4)" in payload["scene_plan_note"]
