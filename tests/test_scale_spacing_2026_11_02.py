"""9:16 scale: clear air between the drawing and its words; the subject's block is labelled (2026-11-02)."""

import json
import shutil

import numpy as np
import pytest
from PIL import Image

from src import graphics
from omission_ledger import omission_ledger  # noqa: F401  (autouse: the ledger round each test, as make_all)

FFMPEG = shutil.which("ffmpeg")
DEPTH = {"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "Derinkuyu underground city depth",
         "approximate": True}
HEIGHT = {"value": 105.0, "unit": "ft", "dimension": "height", "subject": "Kailasa Temple monolith height",
          "approximate": True}


def _render(fact, tmp_path):
    clip = graphics.render_scale(fact, tmp_path / "graphic_scale.mp4")
    record = json.loads((tmp_path / "graphic_scale.mp4.contrast.json").read_text(encoding="utf-8"))
    last = np.asarray(Image.open(clip.with_suffix(".jpg")).convert("RGB"), dtype=np.int32)
    return record, last


@pytest.mark.skipif(not FFMPEG, reason="FFmpeg renders the clip")
@pytest.mark.parametrize("fact", [DEPTH, HEIGHT])
def test_nothing_is_drawn_just_above_the_line_of_meaning(fact, tmp_path) -> None:
    """FX-MOTION round 4 (lander ruling 2026-12-04): the 9:16 Reel's compact scale has no line of meaning (the narration
    says it; the 16:9 deep dive keeps it): no meaning row is drawn, the drawing takes the freed foot of the Reel box
    (its words stay inside it), and nothing is drawn below the box (the caption band)."""
    record, last = _render(fact, tmp_path)
    assert not [e for e in record["elements"] if e["name"].startswith("meaning")]
    _x0, _y0, _x1, y1 = graphics.get_text_box(1080, 1920)
    assert max(e["box"][3] for e in record["elements"]) <= y1
    band = last[y1 + 12:y1 + 60, 70:880]   # under the box: the caption band's ground, nothing of the graphic
    assert np.abs(band - np.array(graphics.SEA)).max() < 40


@pytest.mark.skipif(not FFMPEG, reason="FFmpeg renders the clip")
def test_the_height_block_carries_its_hedged_figure(tmp_path) -> None:
    record, _ = _render(HEIGHT, tmp_path)
    # lander ruling (FX-MOTION round 5): never two copies of one figure on the 9:16 Reel's compact drawing: the
    # heading states the hedged figure and the block carries none
    head = next(e for e in record["elements"] if e["name"] == "figure")
    assert head["text"].startswith("ABOUT 105 FT") and head["drawn"] >= 4.5
    assert not any(e["name"] == "block_label" for e in record["elements"])
