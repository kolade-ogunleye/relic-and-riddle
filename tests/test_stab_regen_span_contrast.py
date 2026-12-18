"""Stability (production 2026-12-18): a release failed its text contrast because a 9:16 timeline's gap label
("ABOUT 1,500 YEARS LATER") measured 4.46:1 on the graded frame. Its tier (STONE) was taken at 4.5 as planned on the
ground; the master's colour path then took it under. A tier is now taken only with the placement margin
(brand.PLACE_TARGET), so the label clears 4.5 on the graded frame on every ground timeline_backdrop makes, the
brightest (a white photo) included. The clip is composed for real and its last frame graded by ffmpeg; only the
video encode is skipped."""

import json
import shutil
from pathlib import Path

import pytest
from omission_ledger import omission_ledger as omission_ledger  # autouse: the ledger round each test, as make_all
from PIL import Image

from src import brand, graphics

EVENTS = [{"year": 300, "approximate": True, "label": "Builders cut the first chambers"},
          {"year": 1800, "approximate": True, "label": "Workers find the halls again"}]


@pytest.fixture
def composed_only(monkeypatch):
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 2.0)   # long enough for the span to land
    monkeypatch.setattr(graphics, "record_nontext", lambda *a, **k: None)

    def encode(frames, out, n, width=None, height=None):
        for _ in frames:
            pass
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"")
        return Path(out)
    monkeypatch.setattr(graphics, "_encode", encode)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="the graded frame needs ffmpeg")
@pytest.mark.parametrize("grey", [208, 255], ids=["stone-planned-4.54", "white-photo-worst-case"])
def test_a_gap_label_clears_the_gate_on_the_graded_frame(tmp_path, composed_only, grey):
    photo = tmp_path / "photo.png"
    Image.new("RGB", (1200, 2000), (grey, grey, grey)).save(photo)
    out = graphics.render_timeline(EVENTS, tmp_path / "graphics" / "graphic_timeline.mp4", 1080, 1920, photo=photo)
    rec = json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    gaps = [e for e in rec["elements"] if e["name"].startswith("gap")]
    assert gaps and rec["graded"], rec
    for e in gaps:
        assert e["planned"] >= brand.PLACE_TARGET and e["graded"] >= brand.TEXT_CONTRAST, e
