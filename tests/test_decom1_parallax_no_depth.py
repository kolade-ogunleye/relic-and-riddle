"""Decommission 2026-12-08 (row 6): parallax.render_clip computed a Depth Anything V2 depth map for every scene clip
and never read it (the move is a pure affine Ken Burns). The call, the model code and the model's manifest entry are
gone; the clips are pixel-identical (measured on a real still before and after) and need no model file."""
import json
from pathlib import Path

from PIL import Image

from src import parallax

ROOT = Path(__file__).resolve().parent.parent


def test_no_depth_model_is_loaded_or_needed():
    for gone in ("depth_map", "_session", "MODEL_PATH", "_INFERENCE_LOCK"):
        assert not hasattr(parallax, gone), gone
    assert parallax.available()     # OpenCV alone renders the move


def test_scene_clips_render_without_a_model_file(tmp_path, monkeypatch):
    still = tmp_path / "beat01_1.jpg"
    Image.new("RGB", (64, 96), (90, 70, 50)).save(still)
    drawn = []

    def fake_clip(image_path, out_path, duration, preset="push", variant=0, **kw):
        drawn.append((Path(image_path).name, preset))
        Path(out_path).write_bytes(b"clip")
        return out_path
    monkeypatch.setattr(parallax, "render_clip", fake_clip)
    out = parallax.render_scenes([still], [3.0], tmp_path / "parallax", 0.4)
    assert drawn == [("beat01_1.jpg", parallax.HOOK_PRESET)] and Path(out[0]).name == "scene_01.mp4"


def test_the_depth_model_is_no_longer_a_provisioned_file():
    manifest = json.loads((ROOT / "tools" / "MANIFEST.json").read_text(encoding="utf-8"))
    assert not [f for f in manifest["files"] if "depth_anything" in f["file"]]
    assert "depth_anything" not in (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "depth_map" not in (ROOT / "scripts" / "runtime_probe.py").read_text(encoding="utf-8")
