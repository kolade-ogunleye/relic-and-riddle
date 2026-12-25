"""rc92 review, H1 and M3: a picture that needs a word on screen carries it on every frame it shows on, the loop
bridge's second included, and the release reads that from the master's own frames.

Before: the Reel's last picture ran on through the one-second loop bridge without its word (a reconstruction, and every
AI picture that ended a Reel), and the release check believed the composition record's claim that the word was drawn."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import config, footage, label_frames, release
from src import video_composer as vc

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required to render a master")
AI, CLIP = "AI-GENERATED", "RECONSTRUCTION"


def _pictures(folder: Path) -> dict[str, Path]:
    """Plain light pictures, so that whatever stands in the badge's corner is the badge: two credited photos, an AI
    illustration and a reconstruction clip."""
    folder.mkdir(parents=True)
    out = {}
    for name in ("photo", "photo2", "ai"):
        out[name] = folder / {"photo": "01_a.jpg", "photo2": "02_a.jpg", "ai": "gap_gen_beat01.jpg"}[name]
        Image.new("RGB", (1200, 2100), (200, 190, 170)).save(out[name])
    (folder / "credits.json").write_text(json.dumps([{"file": "01_a.jpg"}, {"file": "02_a.jpg"}]), encoding="utf-8")
    out["clip"] = folder / "footage_01.mp4"
    film = folder / "film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xC8BEAA:s=800x1080:r=25:d=3",
                    "-pix_fmt", "yuv420p", str(film)], check=True)
    footage.make_segment(film, {"width": 800, "height": 1080, "duration": 3.0, "segment": {"seconds": 3}}, out["clip"])
    out["clip"].with_suffix(".json").write_text(json.dumps({"framing": "window", "seconds": 3.0}), encoding="utf-8")
    return out


def _reel(tmp_path: Path, names: str) -> Path:
    import soundfile as sf

    from src.audio_engine import AudioEngine
    pictures = _pictures(tmp_path / "pictures")
    t = np.arange(48000 * 4) / 48000
    voice = tmp_path / "voiceover.wav"
    sf.write(voice, 0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)), 48000)
    bed = AudioEngine().generate_ambient_bed(5.05, tmp_path / "ambient_bed.wav")
    words = [{"word": w, "start": 0.3 + 0.8 * i, "dur": 0.5} for i, w in enumerate("Old walls still stand.".split())]
    master = tmp_path / "t_master.mp4"
    vc.VideoComposer().compose_video([pictures[n] for n in names.split()], voice, bed, words, 4.0, master,
                                     durations=[1.5, 1.0, 1.5], end_card="Send this")
    return master


def _marked(master: Path) -> list[int]:
    """The master's frames with a badge in its corner, by the spread of the pixels there."""
    x0, y0, x1, y1 = vc.recon_badge_geometry(1080, 1920)["box"]
    w, h = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    crop = f"crop={w}:{h}:{x0 // 2 * 2}:{y0 // 2 * 2}"
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(master), "-vf", crop, "-f", "rawvideo", "-pix_fmt", "gray",
                          "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(out, np.uint8).reshape(-1, w * h)
    return [i for i, f in enumerate(frames) if int(f.max()) - int(f.min()) > 150]


def _check(master: Path) -> dict:
    (found,) = release.screen_label_check(master)
    return found


@pytest.mark.parametrize("names, word, marked", [
    ("photo photo2 clip", CLIP, range(75, 150)),     # its beat, then the whole bridge
    ("photo photo2 ai", AI, range(75, 150)),
    ("ai photo photo2", AI, [*range(45), *range(130, 150)])])   # and from where the first picture starts to show again
def test_the_loop_bridge_carries_its_pictures_word_frame_by_frame(tmp_path, names, word, marked):
    master = _reel(tmp_path, names)
    manifest = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert manifest["end_card"]["duration_s"] == 1.0
    assert _marked(master) == list(marked)
    found = _check(master)
    assert found["status"] == "pass", found
    # the check looks at the frames: the same record beside a master without its words is held
    bare = tmp_path / "bare_master.mp4"
    x0, y0, x1, y1 = vc.recon_badge_geometry(1080, 1920, label=word)["box"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(master), "-vf", f"drawbox={x0}:{y0}:{x1 - x0}:{y1 - y0}:"
                    f"0xC8BEAA:fill:enable='gte(n,140)'", "-an", str(bare)], check=True)
    shutil.copy(master.with_suffix(".composition.json"), bare.with_suffix(".composition.json"))
    held = _check(bare)
    assert held["status"] == "needs_review" and held["measurement"]["unlabelled"][0]["frames"] == [140, 149]
    assert word in held["detail"][0] and "4.67 s to 4.97 s" in held["detail"][0]


def test_two_different_words_make_no_bridge(tmp_path):
    master = _reel(tmp_path, "ai photo clip")
    manifest = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert not manifest["end_card"]["duration_s"] and "RECONSTRUCTION" in manifest["end_card"]["problems"][0]
    assert _marked(master) == [*range(45), *range(75, 120)] and _check(master)["status"] == "pass"


def test_real_pictures_need_no_word(tmp_path):
    master = tmp_path / "m.mp4"
    photo = _pictures(tmp_path / "p")["photo"]
    master.with_suffix(".composition.json").write_text(json.dumps(
        {"scenes": {str(photo): "x"}, "scene_frames": [[str(photo), 0, 30]]}), encoding="utf-8")
    assert release.screen_label_check(master) == []


@pytest.mark.parametrize("damage", ["gone", "damaged", "freed"])
def test_a_clip_whose_record_cannot_say_it_is_real_counts_as_unlabelled(tmp_path, damage):
    """M3. Before: such a clip in a master of an earlier release passed both label checks."""
    clip = tmp_path / "footage_01.mp4"
    clip.write_bytes(b"clip")
    if damage == "damaged":
        clip.with_suffix(".json").write_text("{bad", encoding="utf-8")
    if damage == "freed":
        clip.unlink()
    master = tmp_path / "m.mp4"
    record = {"scenes": {str(clip): "x"}, "ai_label_untraced": []}
    master.with_suffix(".composition.json").write_text(json.dumps(record), encoding="utf-8")
    assert label_frames.word_for(str(clip)) == CLIP
    assert _check(master)["status"] == "needs_review"


@pytest.mark.parametrize("name, word, other", [("ai", AI, CLIP), ("clip", CLIP, AI)])
def test_a_composed_16x9_video_is_read_as_it_was_drawn(tmp_path, name, word, other):
    """Delta review F1. Before: the check looked for the letters 4 px too high and 2 px too far left on 16:9, so a video
    with its label plainly there was held."""
    import soundfile as sf

    from src.audio_engine import AudioEngine
    pictures = _pictures(tmp_path / "pictures")
    rng = np.random.default_rng(2)   # a busy picture under the badge, then a white one beside it
    for n, grid in (("ai", rng.integers(0, 2, (240, 400, 1)) * 255), ("photo", np.full((240, 400, 1), 255))):
        Image.fromarray(np.kron(grid, np.ones((5, 5, 3))).astype("uint8")).save(pictures[n])
    t = np.arange(48000 * 4) / 48000
    voice = tmp_path / "voiceover.wav"
    sf.write(voice, 0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)), 48000)
    bed = AudioEngine().generate_ambient_bed(4.0, tmp_path / "ambient_bed.wav")
    words = [{"word": w, "start": 0.3 + 0.8 * i, "dur": 0.5} for i, w in enumerate("Old walls still stand.".split())]
    master = tmp_path / "t_master.mp4"
    vc.VideoComposer().compose_deep_dive([pictures["photo"], pictures[name]], voice, bed, words, 4.0, master,
                                         durations=[1.5, 2.5])
    found = _check(master)
    assert found["status"] == "pass", found

    x0, y0, x1, y1 = vc.recon_badge_geometry(1920, 1080, label=word)["box"]
    sheet = tmp_path / "other.ass"
    sheet.write_text(vc.badge_sheet(other, "top_left", 1920, 1080), encoding="utf-8")
    out = f"drawbox={x0 - 2}:{y0 - 2}:{x1 - x0 + 4}:{y1 - y0 + 4}:0xC8BEAA:fill"
    swapped = f"{out},{vc.subtitles_filter(sheet, config.FONTS_DIR)}"
    for case, drawn in (("painted out", out), ("the other word", swapped)):
        changed = tmp_path / f"{case.replace(' ', '_')}_master.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(master), "-vf", drawn, "-an",
                        str(changed)], check=True)
        shutil.copy(master.with_suffix(".composition.json"), changed.with_suffix(".composition.json"))
        held = _check(changed)
        assert held["status"] == "needs_review" and held["measurement"]["unlabelled"][0]["frames"] == [45, 119], case


def test_the_check_takes_its_pixels_from_the_badge_as_it_is_drawn(monkeypatch):
    """The two cannot drift apart: the badge moved in the composer's own drawing call moves the check's pixels too."""
    label_frames._masks.cache_clear()
    _box, before, _plate = label_frames._masks(CLIP, 1920, 1080, "top_left")
    events, at = vc.badge_events, vc.recon_badge_geometry(1920, 1080, label=CLIP)["text_pos"][0]
    monkeypatch.setattr(vc, "badge_events", lambda *a: [
        (layer, style, text.replace(f"pos({at},", f"pos({at + 5},"))
        for layer, style, text in events(*a)])
    label_frames._masks.cache_clear()
    _box, after, _plate = label_frames._masks(CLIP, 1920, 1080, "top_left")
    label_frames._masks.cache_clear()
    assert (np.roll(before, 5, axis=1) == after).mean() > 0.99 and (before == after).mean() < 0.95
