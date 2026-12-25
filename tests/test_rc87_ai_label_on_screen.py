"""rc87 (operator ruling 2026-12-21): one on-screen AI label, AI-GENERATED, over every AI-made picture or clip.

- Which scenes carry it is the platforms' AI-label rule (ai_label.on_screen, trace's verdict): an AI illustration, an
  AI motion clip (src/motion.py, lineage operation ai_motion) and any copy of either; never a real photo, its upscale
  or its parallax move. Before rc87 the composer matched gap_gen_/gen_ stems only, so an AI motion clip went out with
  no label (16 of 33 production-sample runs), and an unreadable lineage silently passed as no AI.
- A scene the rule cannot trace is neither labelled nor passed: the composer records it (composition manifest
  "ai_label_untraced") and the release gate holds the video for review (ai_label_on_screen: needs_review).
- The wording is exactly AI-GENERATED on the video (9:16 and 16:9), the Reel cover and the YouTube thumbnail; the 16:9
  badge is 32 px at 1080 high (26 before), the 9:16 one stays 30.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import ai_label, hold_advice, release
from src import video_composer as vc
from src.lineage import record_derived, sidecar

LABEL = "AI-GENERATED"


def _photo(folder: Path, name: str = "01_commons.jpg", colour=(120, 110, 100)) -> Path:
    """A credited photo: listed in its folder's credits.json (a sourced photo's record)."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    Image.new("RGB", (64, 64), colour).save(p)
    credits = folder / "credits.json"
    rows = json.loads(credits.read_text(encoding="utf-8")) if credits.is_file() else []
    credits.write_text(json.dumps(rows + [{"file": name}]), encoding="utf-8")
    return p


def _record(path: Path, operation: str, sources: list[Path], settings: dict | None = None) -> Path:
    """The lineage record src/lineage.py writes beside a derived file (record_derived)."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"clip " + path.name.encode())
    record_derived(path, sources, operation, settings)
    return path


def _motion_clip(run: Path, anchor_from: Path) -> Path:
    """An AI motion clip as src/motion.py records it: motion/motion_01.mp4, operation ai_motion, made from an anchor."""
    anchor = run / "motion" / "motion_01_anchor.jpg"
    anchor.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(anchor_from, anchor)
    _record(anchor, "motion_anchor", [anchor_from])
    return _record(run / "motion" / "motion_01.mp4", "ai_motion", [anchor],
                   {"provider": "kling-3.0", "ai_generated": True})


# ------------------------------------------------------------------------------------------------ which scenes
HALF = 0.5 / 30   # half a frame at VIDEO_FPS: each badge edge sits half a frame before a frame


def test_an_ai_motion_clip_gets_the_badge_over_its_beat(tmp_path):
    """Failed before rc87 ([]: the stem rule never saw a motion clip). Fix round 1: at a hard cut exactly the clip's
    frames (failed with the fixed TRANS_DUR / 2 pad: (2.8, 6.2), 6 frames over each real neighbour)."""
    photo = _photo(tmp_path / "assets" / "topic")
    run = tmp_path / "output" / "run_x"
    clip = _motion_clip(run, photo)
    parallax = _record(run / "parallax" / "scene_03.mp4", "parallax", [photo])
    got = vc.reconstruction_badge_intervals([parallax, clip, parallax], [3.0, 3.0, 3.0], 9.0)
    assert got == [(round(3.0 - HALF, 4), round(6.0 - HALF, 4))]
    assert ai_label.untraced_scenes([parallax, clip, parallax]) == []


def test_an_ai_illustration_and_a_copy_of_one_get_the_badge(tmp_path):
    art = tmp_path / "gap_gen_beat04.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    copy = _record(tmp_path / "cache" / "upscaled" / "beat04_ab12.jpg", "upscale", [art])
    photo = _photo(tmp_path / "assets" / "topic")
    assert vc.reconstruction_badge_intervals([photo, art, photo, copy], [2.0, 2.0, 2.0, 2.0], 8.0) == [
        (round(2.0 - HALF, 4), round(4.0 - HALF, 4)), (round(6.0 - HALF, 4), round(8.0 - HALF, 4))]


# ------------------------------------------------------------------------------------------------ badge timing
def _ass_s(t: float) -> float:
    """An event time as the captions file stores it (centiseconds, VideoComposer._format_ass_time)."""
    return int(round(max(0.0, t) * 100)) / 100


def _visible_frames(durations, vo_dur, ai, act_cuts=None, hook_fade_at=None) -> set[int]:
    """Frames on which an AI scene shows in the composed picture, from the compositor's own rule: a clip spans
    scene_timeline's [start, end); at a dissolve it is transparent at the dissolve's ends (xfade progress 0 / 1);
    under the hook, from the first frame after its dissolve starts (the hook mask's ramp is 0 there)."""
    line = vc.scene_timeline(durations, vo_dur, act_cuts)
    total = round(line["ends"][-1] * 30)
    out = set()
    for f in range(total):
        t = f / 30
        for i in ai:
            a, b = line["starts"][i], line["ends"][i]
            after = t > a + 1e-9 if i > 0 and line["fades"][i - 1] else t >= a - 1e-9
            if i == 0 and hook_fade_at is not None:
                after = t > hook_fade_at + 1e-9
            if after and t < b - 1e-9:   # at a tail dissolve's end it is transparent; at a hard cut the next shows
                out.add(f)
    return out


def _badged_frames(intervals, offset_s=0.0, total=300) -> set[int]:
    """Frames libass draws the badge on: event [start, end) in the file's centiseconds, video clock."""
    return {f for f in range(total) for a, b in intervals
            if _ass_s(a + offset_s) <= f / 30 < _ass_s(b + offset_s)}


def test_at_an_act_dissolve_the_badge_covers_the_whole_crossfade(tmp_path):
    """16:9 act cuts dissolve over act_dissolve_s (0.5 s): the badge pads half of it each side, 0.25 s (failed with
    the fixed 0.2 s pad: 0.05 s of the AI clip unlabelled on each side)."""
    photo = _photo(tmp_path / "assets" / "topic")
    clip = _motion_clip(tmp_path / "output" / "run_x", photo)
    assert vc.act_dissolve_s() == 0.5
    got = vc.reconstruction_badge_intervals([photo, clip, photo], [3.0, 3.0, 3.0], 9.0, act_cuts=[3.0, 6.0])
    assert got == [(2.75, 6.25)]
    # one act cut, one hard cut: each edge by its own boundary
    got = vc.reconstruction_badge_intervals([photo, clip, photo], [3.0, 3.0, 3.0], 9.0, act_cuts=[6.0])
    assert got == [(round(3.0 - HALF, 4), 6.25)]


def test_an_ai_scene_0_under_the_opening_hook_is_labelled_from_the_hooks_dissolve(tmp_path):
    """The hook dissolves into scene 0 from HOOK_HOLD (1.07 s) to the caption offset (1.4 s); the badge starts on the
    first frame after 1.07 s (video frame 33, 1.1 s), not at the offset (failed: the badge started at 1.4 s, the
    clip visible ~0.33 s unlabelled). Caption clock: video seconds less the offset; the file stores video time."""
    from src.design_cards import HOOK_HOLD
    photo = _photo(tmp_path / "assets" / "topic")
    clip = _motion_clip(tmp_path / "output" / "run_x", photo)
    got = vc.reconstruction_badge_intervals([clip, photo], [3.0, 2.0], 5.0, offset_s=1.4,
                                            hook_fade_at=min(HOOK_HOLD, 1.4))
    assert got == [(round(32.5 / 30 - 1.4, 4), round(3.0 - HALF - 1.4, 4))]
    ass = tmp_path / "t_captions.ass"
    vc.VideoComposer().build_subtitles([{"word": "Walls", "start": 0.2, "dur": 0.5}], ass, width=1080, height=1920,
                                       reconstruction_intervals=got, timeline_offset_s=1.4)
    badge = [ln for ln in ass.read_text(encoding="utf-8").splitlines() if ",ReconBadge," in ln]
    assert [ln.split(",")[1:3] for ln in badge] == [["0:00:01.08", "0:00:02.98"]]


@pytest.mark.parametrize("act_cuts", [None, [2.0], [2.0, 5.5], [5.5]])
@pytest.mark.parametrize("hook", [None, 1.07])
def test_the_badge_is_drawn_on_exactly_the_frames_an_ai_scene_shows(tmp_path, act_cuts, hook):
    """Every case at once, frame by frame on the file's centisecond times: no frame of a real neighbour badged, no
    frame of an AI scene missed, at hard cuts, dissolves, under the hook, scenes on and off frame boundaries."""
    photo = _photo(tmp_path / "assets" / "topic")
    clip = _motion_clip(tmp_path / "output" / "run_x", photo)
    art = tmp_path / "gap_gen_beat03.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    scenes, durs = [clip, photo, art, clip, photo], [2.0, 1.7, 1.8, 1.27, 1.73]
    offset = 1.4 if hook else 0.0
    got = vc.reconstruction_badge_intervals(scenes, durs, sum(durs), act_cuts=act_cuts, offset_s=offset,
                                            hook_fade_at=hook)
    want = _visible_frames(durs, sum(durs), [0, 2, 3], act_cuts, hook)
    assert _badged_frames(got, offset) == want


def test_a_real_photo_its_upscale_and_its_parallax_move_get_no_badge(tmp_path):
    photo = _photo(tmp_path / "assets" / "topic")
    up = _record(tmp_path / "cache" / "upscaled" / "01_commons_ab12.jpg", "upscale", [photo])
    move = _record(tmp_path / "output" / "run_x" / "parallax" / "scene_01.mp4", "parallax", [up])
    scenes = [photo, up, move]
    assert [ai_label.on_screen(s)[0] for s in scenes] == ["real", "real", "real"]
    assert vc.reconstruction_badge_intervals(scenes, [2.0, 2.0, 2.0], 6.0) == []
    assert ai_label.untraced_scenes(scenes) == []


def test_an_unreadable_lineage_is_neither_labelled_nor_passed(tmp_path):
    """Failed before rc87: the composer's own check returned False on an unreadable lineage (no badge, no record), so
    the clip went out silently unlabelled. Now it is not labelled AI either; it is recorded and holds the release."""
    photo = _photo(tmp_path / "assets" / "topic")
    clip = tmp_path / "output" / "run_x" / "parallax" / "scene_02.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"clip")
    sidecar(clip).write_text("{not json", encoding="utf-8")
    bare = tmp_path / "output" / "run_x" / "clip_without_record.mp4"
    bare.write_bytes(b"clip")
    assert ai_label.on_screen(clip)[0] == ai_label.on_screen(bare)[0] == "unknown"
    assert vc.reconstruction_badge_intervals([photo, clip, bare], [2.0, 2.0, 2.0], 6.0) == []
    untraced = ai_label.untraced_scenes([photo, clip, bare, clip])
    assert [u["scene"] for u in untraced] == ["scene_02.mp4", "clip_without_record.mp4"]
    assert "cannot be read" in untraced[0]["why"] and "no record" in untraced[1]["why"]


def test_a_trace_that_raises_is_untraced_not_passed(monkeypatch, tmp_path):
    def boom(*_a, **_k):
        raise RuntimeError("a record that cannot be followed")
    monkeypatch.setattr(ai_label, "trace", boom)
    want = ("unknown", "the records of x.jpg cannot be followed (RuntimeError)")
    assert ai_label.on_screen(tmp_path / "x.jpg") == want



def test_an_old_masters_freed_scene_is_verified_from_the_runs_provenance_ledger(tmp_path, monkeypatch):
    """rc87 F1 (failed on b8577f8b: needs_review, "scene_01.mp4 is missing"): an older run's parallax clip freed
    after the master was made is verified from provenance.json, bound by sha256 to a credited photo still here (as
    the Story and carousel checks do, QF-65d), so the old master passes; with no ledger to prove it, it is held."""
    from tests.test_qf65d_older_stills_provenance import _older_run
    run, _ = _older_run(tmp_path, monkeypatch)
    master = run / "topic_master.mp4"
    assert not (run / "parallax").exists()
    assert release.ai_label_on_screen_check(master)["status"] == "pass"
    (run / "provenance.json").unlink()
    held = release.ai_label_on_screen_check(master)
    assert held["status"] == "needs_review"
    assert held["detail"] == ["beat 1's moving shot (its file is gone and the run kept no record of its files) cannot "
                              "be checked for AI: this video was made before the label existed. Re-render it to label "
                              "it."]


def test_a_source_record_that_cannot_be_followed_holds_the_old_master_and_never_raises(tmp_path, monkeypatch):
    """rc87 FU-2 (failed on 25e93f1e: RuntimeError out of ai_label._ledger_scene, so write_release_report crashed):
    the ledger path traces the freed clip's photo again; a record that cannot be followed there is "unknown", held
    with its reason, as on_screen does for the scene itself."""
    from tests.test_qf65d_older_stills_provenance import _older_run
    run, photo = _older_run(tmp_path, monkeypatch)
    real = ai_label.trace

    def broken(path, *a, **k):
        if Path(str(path)).name == photo.name:
            raise RuntimeError("broken record")
        return real(path, *a, **k)
    monkeypatch.setattr(ai_label, "trace", broken)
    held = release.ai_label_on_screen_check(run / "topic_master.mp4")
    assert held["status"] == "needs_review"
    assert held["detail"] == ["beat 1's moving shot (its file is gone and its photo's record cannot be read) cannot be "
                              "checked for AI: this video was made before the label existed. Re-render it to label it."]


def test_a_freed_clip_the_ledger_shows_real_but_holds_for_rights_is_not_an_ai_label_hold(tmp_path, monkeypatch):
    """rc87 FU-A1 (failed on 25e93f1e: "cannot be shown to be AI-made or real"): the ledger shows the clip made from
    a credited photo, nothing AI; only its rights are held, which asset_rights (Photo rights) holds, not this check."""
    from tests.test_qf65d_older_stills_provenance import _older_run
    run, _ = _older_run(tmp_path, monkeypatch)
    ledger = json.loads((run / "provenance.json").read_text(encoding="utf-8"))
    for asset in ledger["assets"]:
        if asset["file"] == "scene_01.mp4":
            asset.pop("rights_status")
    (run / "provenance.json").write_text(json.dumps(ledger), encoding="utf-8")
    rows, decisions = ai_label.scene_verdicts(run, run / "topic_master.composition.json")
    assert [(Path(sc).name, v, held) for sc, v, _, held in rows] == [("scene_01.mp4", "unknown", True),
                                                                      ("graphic_map.mp4", "real", False)]
    assert decisions[0]["decision"] == "held"
    assert release.ai_label_on_screen_check(run / "topic_master.mp4")["status"] == "pass"


def test_the_untraced_reasons_are_said_in_plain_words():
    """rc87 final wording: no file names, provenance.json or checksums on the card; the developer's words stay in
    the records and logs."""
    said = release._untraced_why
    ledger = "scene_04.mp4 is missing, and provenance.json cannot verify it: "
    assert said("scene_04.mp4", ledger + "02_commons.jpg here is not the recorded photo (checksum mismatch)") == (
        "its file is gone and its photo is not the one recorded")
    assert said("scene_04.mp4", ledger + "it does not show what made scene_04.mp4") == (
        "its file is gone and the run's records do not show what made it")
    assert said("scene_04.mp4", ledger + "the run has none") == (
        "its file is gone and the run kept no record of its files")
    assert said("scene_04.mp4", "the record of scene_04.mp4 cannot be read") == "its record cannot be read"
    for text in (said("scene_04.mp4", ledger + w) for w in ("no record of scene_04.mp4", "something new")):
        assert not any(dev in text for dev in ("provenance", "checksum", ".mp4", ".jpg")), text


def test_nine_freed_scenes_with_one_reason_are_one_short_finding_with_the_advice_last(tmp_path, monkeypatch):
    """rc87 FU-1 (failed on 25e93f1e: one 2214-char finding, each scene repeating its own copy of the reason, as on
    production run trepanation_miracle_1793711111): the scene's own name leaves the reason, so the nine share it;
    three are named, then "and 6 more"; the advice ends the line on every surface."""
    scenes = [tmp_path / "parallax" / f"scene_0{k}.mp4" for k in range(1, 10)]
    master = _old_master(tmp_path / "nine", scenes, False)
    rows = [(str(sc), "unknown", f"{sc.name} is missing, and provenance.json cannot verify it: the rights of {sc.name} "
             "are not verified: rights unverified, and the licence record of its photo has no author or title", False)
            for sc in scenes]
    monkeypatch.setattr(ai_label, "scene_verdicts", lambda *_a: (rows, []))
    report = {"checks": [release.ai_label_on_screen_check(master)]}
    head = ("On-screen AI label: the moving shots at beats 1, 2, 3 and 6 more (each: its file is gone and its records "
            "cannot confirm it) cannot be checked for AI: this video was made before the label existed. ")
    for surface, advice in ((hold_advice.BOOKED, "A new version labels it."),
                            (hold_advice.REVIEW, "Regenerate makes a new version that labels it."),
                            (hold_advice.FAILED, "A new render labels it.")):
        (line,) = release.plain_block_reasons(report, surface=surface)
        assert line == head + advice and len(line) <= 300, (len(line), line)   # 2214 chars before; a notice: 300
    held = [(sc, v, w, True) for sc, v, w, _ in rows]   # the same scenes held for rights only: no AI-label hold
    monkeypatch.setattr(ai_label, "scene_verdicts", lambda *_a: (held, []))
    assert release.ai_label_on_screen_check(master)["status"] == "pass"


def test_an_old_masters_ai_motion_clip_is_held_in_plain_words_on_each_surface(tmp_path, monkeypatch):
    """rc87 F2 (failed on b8577f8b: "motion_01.mp4: AI-made (AI motion clip (motion_01.mp4, kling))", the advice after
    every scene): the clip by its plain name and its beat, subject first, the reason after, the advice last, each
    surface in its own words."""
    from src.asset_names import operator_text
    from tests.test_qf65d_older_stills_provenance import _older_run
    assert operator_text("motion/motion_02.mp4 is missing") == "AI motion clip 2 is missing"
    run, _ = _older_run(tmp_path, monkeypatch, "motion")   # scenes: beat 1 parallax, beat 2 map, beat 3 AI motion
    report = {"checks": [release.ai_label_on_screen_check(run / "topic_master.mp4")]}
    said = ("On-screen AI label: the AI motion clip at beat 3 is AI-made but has no AI-GENERATED label: this video was "
            "made before the label existed. ")
    assert release.plain_block_reasons(report, surface=hold_advice.BOOKED) == [said + "A new version labels it."]
    assert release.plain_block_reasons(report, surface=hold_advice.REVIEW) == [
        said + "Regenerate makes a new version that labels it."]
    assert release.plain_block_reasons(report, surface=hold_advice.FAILED) == [said + "A new render labels it."]
    assert "motion_0" not in str(release.plain_block_reasons(report))


def test_then_and_now_and_photo_callouts_trace_to_the_photos_they_draw_on(tmp_path):
    """Fix round 1, A1 (failed: no lineage record, so "unknown", and the master held; production sample
    run_roman_self_healing_concrete: graphic_thennow.mp4). Our own drawing over credited photos traces "real"; over an
    AI picture it traces "ai" (labelled)."""
    from src import callouts, then_now
    old, new = _photo(tmp_path / "assets" / "topic", "then_0.jpg"), _photo(tmp_path / "assets" / "topic", "now_0_0.jpg")
    graphics = tmp_path / "output" / "run_x" / "graphics"
    graphics.mkdir(parents=True)
    pair = graphics / "graphic_thennow.mp4"
    pair.write_bytes(b"then and now")
    assert ai_label.on_screen(pair)[0] == "unknown"
    then_now.record(pair, old, {"year": 1890, "license": "CC0"}, new, {"year": 2020, "license": "CC BY-SA 4.0"})
    assert ai_label.on_screen(pair) == ("real", "")
    rec = json.loads(sidecar(pair).read_text(encoding="utf-8"))
    assert rec["operation"] == "procedural_graphic"
    assert [c["path"] for c in rec["settings"]["source_credits"]] == [str(old.resolve()), str(new.resolve())]
    labelled = graphics / "graphic_labels.mp4"
    labelled.write_bytes(b"callouts")
    callouts.record(labelled, old, ["Harbour wall", "Pier"])
    assert ai_label.on_screen(labelled) == ("real", "") and ai_label.untraced_scenes([pair, labelled]) == []
    art = tmp_path / "gap_gen_beat02.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    over_art = graphics / "graphic_labels_2.mp4"
    over_art.write_bytes(b"callouts over art")
    callouts.record(over_art, art, ["Harbour wall", "Pier"])
    assert ai_label.on_screen(over_art)[0] == "ai"


def test_the_master_render_caches_key_on_the_ai_label_rule(tmp_path):
    """Fix round 1, R3: both masters' render cache rules list src/ai_label.py (the badge's rule; failed: absent), so
    a change to it re-renders: its key (checkpoints.file_inputs) changes with the file's bytes."""
    from src.checkpoints import file_inputs
    root = Path(__file__).resolve().parents[1]
    main = (root / "main.py").read_text(encoding="utf-8")
    assert main.count('Path("src/ai_label.py")') == 2
    for key in ('"sources": file_inputs([*extended_scenes',                                      # 16:9 master
                '"rules": file_inputs([Path("src/video_composer.py"), Path("src/end_card.py")'):    # 9:16 master
        at = main.index(key)
        assert 'Path("src/ai_label.py")' in main[at:main.index("]),", at)], key
    rule = tmp_path / "ai_label.py"
    rule.write_text((root / "src" / "ai_label.py").read_text(encoding="utf-8"), encoding="utf-8")
    before = file_inputs([rule])
    rule.write_text(rule.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert file_inputs([rule]) != before


# ------------------------------------------------------------------------------------------------ the release gate
def _master(tmp_path: Path, manifest: dict | None) -> Path:
    master = tmp_path / "t_master.mp4"
    if manifest is not None:
        master.with_suffix(".composition.json").write_text(json.dumps(manifest), encoding="utf-8")
    return master


def test_the_release_gate_holds_a_video_with_an_untraced_scene_for_review(tmp_path):
    master = _master(tmp_path, {"ai_label_untraced": [{"scene": "scene_02.mp4", "why": "the record of scene_02.mp4 "
                                                                                       "cannot be read"}]})
    check = release.ai_label_on_screen_check(master)
    assert check["name"] == "ai_label_on_screen" and check["status"] == "needs_review"
    assert "scene_02.mp4" in check["detail"][0] and LABEL in check["detail"][0]
    report = {"checks": [check]}
    assert release.blocking_checks(report) == [check]                  # a real post is held
    assert release.blocking_checks(report, dry_run=True) == []         # a dry run shows it and keeps its simulate
    reason = release.plain_block_reasons(report)[0]   # the file as the operator knows it (asset_names.operator_text)
    assert reason.startswith("On-screen AI label: beat 2") and "cannot be read" in reason


def test_the_release_gate_passes_a_traced_video_and_skips_an_unreadable_manifest(tmp_path):
    assert release.ai_label_on_screen_check(_master(tmp_path, {"ai_label_untraced": []}))["status"] == "pass"
    assert release.ai_label_on_screen_check(_master(tmp_path / "a", None)) is None          # no manifest


def _old_master(folder: Path, scenes: list[Path], badge: bool) -> Path:
    """A master composed before rc87: its manifest lists the scenes (path: sha256) with no ai_label_untraced record;
    its captions file draws the old badge or not."""
    folder.mkdir(parents=True, exist_ok=True)
    master = _master(folder, {"scenes": {str(s): "0" * 64 for s in scenes}})
    events = ["Dialogue: 0,0:00:00.30,0:00:00.80,Default,,0,0,0,,Walls"]
    if badge:
        events.append("Dialogue: 3,0:00:01.80,0:00:04.20,ReconBadge,,0,0,0,,{\\an7\\pos(146,302)}AI ILLUSTRATION")
    (folder / "t_master_captions.ass").write_text("[Events]\n" + "\n".join(events) + "\n", encoding="utf-8")
    return master


def test_a_master_composed_before_rc87_is_held_when_its_ai_scene_went_out_unlabelled(tmp_path):
    """Fix round 1, R2 (failed: None, no check, so a booked rc86 master with an AI motion clip posted unlabelled; the
    release report is written again at post time with the deployed code). Decided from the manifest's scenes: an AI
    motion clip (the old composer badged illustrations only), an untraceable scene, or an illustration whose captions
    draw no badge holds it, to be re-rendered."""
    photo = _photo(tmp_path / "assets" / "topic")
    run = tmp_path / "output" / "run_x"
    clip = _motion_clip(run, photo)
    art = run / "gap_gen_beat03.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    gone = run / "parallax" / "scene_05.mp4"   # not here: cannot be traced
    for name, scenes, badge, why in (("motion", [photo, clip], True,
                                      "the AI motion clip at beat 2 is AI-made but has no AI-GENERATED label"),
                                     ("gone", [photo, gone], False, "cannot be checked for AI"),
                                     ("art", [photo, art], False, "the AI illustration of beat 2 has no AI-GENERATED "
                                                                  "label: its captions draw none")):
        check = release.ai_label_on_screen_check(_old_master(tmp_path / name, scenes, badge))
        assert check["status"] == "needs_review", name
        # subject first, the reason after; the advice (one table's, per surface) last, in the same finding
        assert len(check["detail"]) == 1 and why in check["detail"][0], (name, check["detail"])
        assert check["detail"][0].endswith(". " + hold_advice.AI_LABEL_RERENDER)
    report = {"checks": [release.ai_label_on_screen_check(_old_master(tmp_path / "motion2", [clip], True))]}
    assert release.blocking_checks(report) == report["checks"]
    assert release.plain_block_reasons(report, surface=hold_advice.BOOKED) == [
        "On-screen AI label: the AI motion clip at beat 1 is AI-made but has no AI-GENERATED label: this video was "
        "made before the label existed. A new version labels it."]


def test_several_unlabelled_clips_are_one_finding_and_the_advice_is_never_cut(tmp_path):
    """The card shows a check's first three findings: several clips are named together, and the advice ends the
    last finding (at most three: unlabelled AI scenes, unlabelled illustrations, untraceable scenes)."""
    photo = _photo(tmp_path / "assets" / "topic")
    run = tmp_path / "output" / "run_x"
    clip = _motion_clip(run, photo)
    other = _record(run / "motion" / "motion_04.mp4", "ai_motion", [run / "motion" / "motion_01_anchor.jpg"],
                    {"provider": "kling-3.0", "ai_generated": True})
    art = run / "gap_gen_beat06.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    gone = [run / "parallax" / f"scene_0{k}.mp4" for k in (7, 8)]
    photos = [_photo(tmp_path / "assets" / "topic", f"0{k}_commons.jpg") for k in (2, 3, 5)]   # one scene each
    scenes = [clip, photos[0], photos[1], other, photos[2], art, *gone]
    check = release.ai_label_on_screen_check(_old_master(tmp_path / "many", scenes, False))
    report = {"checks": [check]}
    assert len(check["detail"]) == 3
    (line,) = release.plain_block_reasons(report, surface=hold_advice.REVIEW)
    assert line.startswith("On-screen AI label: the AI motion clips at beats 1 and 4 are AI-made but have no "
                           "AI-GENERATED label: this video was made before the label existed; the AI illustration of "
                           "beat 6 has no AI-GENERATED label: its captions draw none; the moving shots at beats 7 and 8"
                           " (each: its file is gone and the run kept no record of its files) cannot be checked for "
                           "AI. ")
    assert line.endswith("Regenerate makes a new version that labels it.") and "more)" not in line


def test_a_master_composed_before_rc87_passes_with_no_ai_scene_or_a_labelled_illustration(tmp_path):
    photo = _photo(tmp_path / "assets" / "topic")
    parallax = _record(tmp_path / "output" / "run_x" / "parallax" / "scene_01.mp4", "parallax", [photo])
    art = tmp_path / "output" / "run_x" / "gap_gen_beat03.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    real = _old_master(tmp_path / "real", [photo, parallax], False)
    assert release.ai_label_on_screen_check(real)["status"] == "pass"
    assert release.ai_label_on_screen_check(_old_master(tmp_path / "art", [photo, art], True))["status"] == "pass"
    held = release.ai_label_on_screen_check(_old_master(tmp_path / "none", [], False))   # lists no scenes
    assert held["status"] == "needs_review"


# ------------------------------------------------------------------------------------------------ wording and size
def test_the_wording_is_exactly_ai_generated_on_every_surface(tmp_path):
    from src import cover_design, still_layout
    from src import youtube_thumbnail as yt
    assert vc.RECON_BADGE_LABEL == LABEL
    words = [{"word": "Ancient", "start": 0.2, "end": 0.6}, {"word": "craft.", "start": 0.6, "end": 1.2}]
    for w, h in ((1080, 1920), (1920, 1080)):
        ass = vc.VideoComposer().build_subtitles(words, tmp_path / f"{w}.ass", width=w, height=h,
                                                 reconstruction_intervals=[(0.0, 2.0)]).read_text(encoding="utf-8")
        badge = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:") and ",ReconBadge," in ln]
        assert len(badge) == 1 and badge[0].endswith("}" + LABEL)
        assert [t for t, _ in vc.recon_badge_geometry(w, h)["lines"]] == [LABEL]
        assert [t for t, _ in vc.recon_badge_geometry(w, h, "top_right")["lines"]] == [LABEL]
    lay = still_layout.Layout("reel_cover", (1080, 1920), (0, 0, 1080, 1920))
    lay.meta["composition"] = {"image_box": [300, 560, 760, 1100]}   # a narrow window
    cover_design._provenance(Image.new("RGB", (1080, 1920), (240, 236, 228)), lay)
    assert lay.meta["provenance"]["label"] == LABEL and lay.meta["provenance"]["lines"] == [LABEL]
    assert [p.text for p in lay.meta["plates"]["provenance"]] == [LABEL]
    _, plan = yt._provenance(Image.new("RGB", (yt.W, yt.H), (240, 236, 228)))
    assert plan.text == LABEL


def test_the_16x9_badge_is_32_px_at_1080_and_the_9x16_badge_stays_30():
    """Failed before rc87 (26)."""
    from src import config
    assert config.RECON_SIZE_WIDE == 32 and config.RECON_SIZE_PORTRAIT == 30
    assert vc.recon_badge_geometry(1920, 1080)["px"] == 32
    assert vc.recon_badge_geometry(3840, 2160)["px"] == 64
    assert vc.recon_badge_geometry(1080, 1920)["px"] == 30


def test_the_cover_labels_a_hero_the_ai_label_calls_ai_made(tmp_path):
    """The covers' flag is the same rule (ai_label.is_ai_picture): a prepared copy of an illustration is labelled
    (the gap_gen_ stem rule missed it); a credited photo is not."""
    from src import visual_engine
    art = tmp_path / "gap_gen_beat02.png"
    Image.new("RGB", (400, 700), (90, 90, 90)).save(art)
    copy = tmp_path / "cache" / "hero_ab12.jpg"
    copy.parent.mkdir()
    Image.new("RGB", (400, 700), (90, 90, 90)).save(copy)
    _record(copy, "upscale", [art])
    photo = _photo(tmp_path / "assets" / "topic", colour=(140, 120, 100))
    Image.new("RGB", (400, 700), (140, 120, 100)).save(photo)
    payload = {"narration_script": "An old wall.", "title": "Old wall"}
    assert visual_engine.youtube_render_inputs(payload, copy)["illustration"] == LABEL   # rc92: the word itself
    assert visual_engine.youtube_render_inputs(payload, photo)["illustration"] == ""


# ------------------------------------------------------------------------------------------------ composed
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required to render a master")
def test_a_composed_master_draws_the_badge_over_the_motion_clip_only(tmp_path):
    """Through compose_video and libass, frame by frame: photo | AI motion clip | photo at hard cuts (frames 45 and
    90). The badge's plate is on the clip's first frame (45) and last (89) and on no photo frame, the last before the
    clip (44) and the first after it (90) included (fix round 1: failed with the 0.2 s pad, frames 39-44 and 90-95
    carried the plate over the photos). The manifest records no untraced scene."""
    import soundfile as sf

    from src.audio_engine import AudioEngine
    sr, vo_dur = 48000, 4.0
    t = np.arange(int(sr * vo_dur)) / sr
    voice = tmp_path / "voiceover.wav"
    sf.write(voice, 0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)), sr)
    bed = AudioEngine().generate_ambient_bed(vo_dur, tmp_path / "ambient_bed.wav")
    photos = [_photo(tmp_path / "assets" / "topic", name, colour=(200, 190, 170))
              for name in ("01_commons.jpg", "02_commons.jpg")]
    for photo in photos:
        Image.new("RGB", (1200, 2100), (200, 190, 170)).save(photo)
    run = tmp_path / "output" / "run_x"
    clip = run / "motion" / "motion_01.mp4"
    clip.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xC8BEAA:s=1080x1920:r=30:d=3",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    _motion_clip(run, photos[0])
    words = [{"word": w, "start": 0.3 + 0.9 * i, "dur": 0.5} for i, w in enumerate("Old walls still stand.".split())]
    master = tmp_path / "t_master.mp4"
    vc.VideoComposer().compose_video([photos[0], clip, photos[1]], voice, bed, words, vo_dur, master,
                                     durations=[1.5, 1.5, 1.0])
    manifest = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert manifest["ai_label_untraced"] == []
    x0, y0, x1, _y1 = vc.recon_badge_geometry(1080, 1920)["box"]
    w, h = (x1 - x0 - 8) // 2 * 2, 2   # the plate's top rows, above the letters (even: yuv420 crops snap to 2)
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(master), "-vf", f"crop={w}:{h}:{x0 + 4}:{y0 + 4}",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    luma = np.frombuffer(out, np.uint8).reshape(-1, h * w).mean(axis=1)
    plate = [i for i, v in enumerate(luma) if v < 80]    # the INK plate; the light picture bare is ~190
    assert plate == list(range(45, 90)), plate
