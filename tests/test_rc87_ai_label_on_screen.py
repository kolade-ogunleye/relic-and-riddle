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

from src import ai_label, release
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
def test_an_ai_motion_clip_gets_the_badge_over_its_beat(tmp_path):
    """Failed before rc87 ([]: the stem rule never saw a motion clip). The clip's beat, half a crossfade either side."""
    photo = _photo(tmp_path / "assets" / "topic")
    run = tmp_path / "output" / "run_x"
    clip = _motion_clip(run, photo)
    parallax = _record(run / "parallax" / "scene_03.mp4", "parallax", [photo])
    got = vc.reconstruction_badge_intervals([parallax, clip, parallax], [3.0, 3.0, 3.0], 9.0)
    assert got == [(3.0 - vc.TRANS_DUR / 2, 6.0 + vc.TRANS_DUR / 2)]
    assert ai_label.untraced_scenes([parallax, clip, parallax]) == []


def test_an_ai_illustration_and_a_copy_of_one_get_the_badge(tmp_path):
    art = tmp_path / "gap_gen_beat04.png"
    Image.new("RGB", (64, 64), (90, 90, 90)).save(art)
    copy = _record(tmp_path / "cache" / "upscaled" / "beat04_ab12.jpg", "upscale", [art])
    photo = _photo(tmp_path / "assets" / "topic")
    assert vc.reconstruction_badge_intervals([photo, art, photo, copy], [2.0, 2.0, 2.0, 2.0], 8.0) == [
        (2.0 - vc.TRANS_DUR / 2, 4.0 + vc.TRANS_DUR / 2), (6.0 - vc.TRANS_DUR / 2, 8.0 + vc.TRANS_DUR / 2)]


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


def test_the_release_gate_passes_a_traced_video_and_skips_older_or_unreadable_records(tmp_path):
    assert release.ai_label_on_screen_check(_master(tmp_path, {"ai_label_untraced": []}))["status"] == "pass"
    assert release.ai_label_on_screen_check(_master(tmp_path / "a", None)) is None          # no manifest
    (tmp_path / "b").mkdir()
    assert release.ai_label_on_screen_check(_master(tmp_path / "b", {"scenes": {}})) is None   # made before rc87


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
    assert visual_engine.youtube_render_inputs(payload, copy)["illustration"] is True
    assert visual_engine.youtube_render_inputs(payload, photo)["illustration"] is False


# ------------------------------------------------------------------------------------------------ composed
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required to render a master")
def test_a_composed_master_draws_the_badge_over_the_motion_clip_only(tmp_path):
    """Through compose_video and libass: the badge's plate is drawn over the AI motion clip's beat and not over the
    photo's, and the manifest records no untraced scene."""
    import soundfile as sf

    from src.audio_engine import AudioEngine
    sr, vo_dur = 48000, 4.0
    t = np.arange(int(sr * vo_dur)) / sr
    voice = tmp_path / "voiceover.wav"
    sf.write(voice, 0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)), sr)
    bed = AudioEngine().generate_ambient_bed(vo_dur, tmp_path / "ambient_bed.wav")
    photo = _photo(tmp_path / "assets" / "topic", colour=(200, 190, 170))
    Image.new("RGB", (1200, 2100), (200, 190, 170)).save(photo)
    run = tmp_path / "output" / "run_x"
    clip = run / "motion" / "motion_01.mp4"
    clip.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xC8BEAA:s=1080x1920:r=30:d=3",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    _motion_clip(run, photo)
    words = [{"word": w, "start": 0.3 + 0.9 * i, "dur": 0.5} for i, w in enumerate("Old walls still stand.".split())]
    master = tmp_path / "t_master.mp4"
    vc.VideoComposer().compose_video([photo, clip], voice, bed, words, vo_dur, master, durations=[2.0, 2.0])
    manifest = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert manifest["ai_label_untraced"] == []
    x0, y0, x1, y1 = vc.recon_badge_geometry(1080, 1920)["box"]

    def plate_luma(at: float) -> float:
        out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at}", "-i", str(master), "-frames:v", "1", "-f",
                              "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        frame = np.frombuffer(out[:1080 * 1920 * 3], np.uint8).reshape(1920, 1080, 3).astype(np.float32)
        return float(frame[y0 + 3:y0 + 6, x0 + 3:x1 - 3].mean())   # the plate's top rows, above the letters
    assert plate_luma(3.0) < 80 < plate_luma(0.8)   # the INK plate over the motion clip; the light photo bare
